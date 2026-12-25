# SPDX-License-Identifier: AGPL-3.0-or-later
"""Two people act at the same moment: lending, stocks, receipts, approvals, registers (#1107).

Closing the minutes of a meeting is among them. Every test lets the second request run into the
open transaction of the first one (``race``) and checks that only one of them wins, or that both
count. The mail workers run a second round while the first one is sending. Clubs, people and
amounts are invented.
"""

import io
import uuid
from collections.abc import Callable, Iterator
from dataclasses import replace
from datetime import UTC, date, datetime, time, timedelta
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import create_engine, func, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.orm.exc import ObjectDeletedError

from tests.accounting_helpers import Books, make_books
from tests.api_helpers import API_SUBJECT, FakeIdp, api_member, bearer, use_fake_idp
from tests.bank_helpers import SHOP_IBAN
from tests.cash_helpers import EVENING, FEST, make_festival
from tests.conftest import recreate_migrated_database
from tests.donation_helpers import (
    confirm,
    give,
    machine_made,
    make_donation_books,
    make_donor,
    signature,
)
from tests.expense_helpers import TODAY, hand_in, join, make_expense_books
from tests.factories import (
    add_member,
    add_piece_entry,
    make_committee_item,
    make_committee_meeting,
    make_committee_section,
    make_committee_topic,
    make_group,
    make_inventory_item,
    make_project,
    make_score_set,
    make_setlist,
    make_task,
    make_user,
)
from tests.fee_run_helpers import TODAY as FEE_DAY
from tests.fee_run_helpers import make_club as make_fee_club
from tests.fee_run_helpers import stop_clock
from tests.helpers import log_in
from tests.race_helpers import Request, race
from tests.register_link_helpers import area_of, give_area, make_person
from tests.test_mail import relay
from tests.test_register_move_group import Club
from tests.test_score_files import make_pdf
from tutti import data_crypto
from tutti.access import GroupContext, load_group_context
from tutti.change_seq import lock_groups
from tutti.clock import today
from tutti.config import Settings
from tutti.db import SETTINGS, get_db
from tutti.filestore import file_store
from tutti.forscore import read_setlist_export
from tutti.groups.account_deletion import delete_account
from tutti.groups.account_lock import GroupMovedError, lock_for_move
from tutti.groups.accounts import AccountError, _lock_moved, create_account, move_group
from tutti.groups.membership import leave_group
from tutti.groups.role_admin import (
    Actor,
    RoleError,
    RoleProblem,
    create_role,
    delete_role,
    lock_group,
    set_member_roles,
)
from tutti.groups.roles import standard_role
from tutti.groups.settings import replace_logo, save_modules
from tutti.loans.service import (
    AlreadyLentError,
    LoanError,
    issue_loan,
    loan_in_group,
    return_loan,
)
from tutti.models import (
    Account,
    AccountingDonationReceipt,
    AccountingEntry,
    AccountingExpenseClaim,
    AccountingMoneyAccount,
    AccountingProposal,
    AccountModuleGroup,
    AccountState,
    AppointmentOrigin,
    AppointmentStatus,
    AttachmentKind,
    BylawKind,
    BylawStatus,
    CashCountKind,
    CashRegisterStatus,
    CommitteeAppointment,
    CommitteeBylaw,
    CommitteeBylawVersion,
    CommitteeDecision,
    CommitteeItem,
    CommitteeMeeting,
    CommitteeTask,
    CommitteeTaskStatus,
    CommitteeTemplate,
    CommitteeTopic,
    DecisionKind,
    DecisionResult,
    EntryDirection,
    ExpenseStatus,
    FeeRunStatus,
    Group,
    GroupRole,
    ImportJob,
    ImportJobStatus,
    Instrument,
    InventoryCount,
    Loan,
    Majority,
    MeetingKind,
    MeetingStatus,
    Membership,
    ObjectEvent,
    PlanningBringCategory,
    PlanningBringPledge,
    PlanningBringSlipTemplate,
    PlanningCashRegister,
    PlanningPerson,
    PlanningProject,
    PlanningRequest,
    PlanningShift,
    PlanningShiftArea,
    PlanningShiftAssignment,
    PlanningShiftDay,
    PlanningTask,
    ProjectStatus,
    ProposalStatus,
    QuotaMetric,
    QuotaProfile,
    ReceiptMail,
    RegisterFeeCharge,
    RegisterFeeDebit,
    RegisterFeeKind,
    RegisterFeeRun,
    RegisterPerson,
    RegisterPersonFee,
    RegisterValue,
    Role,
    RoleAuditEntry,
    RolePermission,
    ScoreSet,
    Setlist,
    SetlistEntry,
    SetlistEntryKind,
    SetlistType,
    ShareLevel,
    ShiftRoleKind,
    StatusMeaning,
    TopicStatus,
    User,
)
from tutti.modules import ModuleNeededError, module_of, switch_modules
from tutti.modules.ausschuss.appointments import (
    AppointmentValues,
    create_appointment,
    delete_appointment,
    set_appointment_status,
    set_reply_sent,
    update_appointment,
    values_from,
)
from tutti.modules.ausschuss.assembly import (
    ElectionValues,
    adopt_bylaw_change,
    create_election,
    delete_election,
)
from tutti.modules.ausschuss.bylaws import (
    ParagraphInput,
    SectionInput,
    create_bylaw,
    create_version,
    delete_bylaw,
    delete_version,
    replace_outline,
    update_bylaw,
)
from tutti.modules.ausschuss.common import CommitteeError
from tutti.modules.ausschuss.common import Person as CommitteePerson
from tutti.modules.ausschuss.decisions import (
    DecisionAssembly,
    DecisionValues,
    create_decision,
    update_decision,
)
from tutti.modules.ausschuss.documents import add_link
from tutti.modules.ausschuss.handover import hand_over
from tutti.modules.ausschuss.meetings import (
    MeetingValues,
    delete_meeting,
    start_meeting,
    submit_for_review,
    update_meeting,
)
from tutti.modules.ausschuss.minutes import change_status
from tutti.modules.ausschuss.tasks import (
    AssigneeValues,
    TaskValues,
    create_task,
    delete_task,
    set_task_note,
    set_task_status,
    update_own_task,
    update_task,
)
from tutti.modules.ausschuss.templates import TemplateValues, create_template, update_template
from tutti.modules.ausschuss.topic_planning import take_into_meeting
from tutti.modules.ausschuss.topics import (
    TopicValues,
    create_topic,
    delete_topic,
    set_topic_status,
    update_topic,
)
from tutti.modules.buchhaltung import (
    donation_mail,
    donation_receipts,
    expense_mail,
    expenses,
)
from tutti.modules.buchhaltung.errors import AccountingError
from tutti.modules.buchhaltung.proposals import link as link_proposal
from tutti.modules.importer.confirm import ConfirmInput, PartInput, confirm_import
from tutti.modules.importer.forscore_upload import import_setlist_export
from tutti.modules.importer.service import create_job
from tutti.modules.inventar import counts
from tutti.modules.inventar.loans import LOAN_KIND as ITEM_LOANS
from tutti.modules.inventar.service import InventoryError
from tutti.modules.inventar.sharing import set_grant
from tutti.modules.leading import LeadingGroupError, claim, set_leading_group
from tutti.modules.mitglieder import fee_charges, fee_preview, fee_runs
from tutti.modules.mitglieder.fees import RegisterFeeError, update_fee
from tutti.modules.mitglieder.membership_sync import sync_account, sync_person
from tutti.modules.mitglieder.people import update_person as update_register_person
from tutti.modules.mitglieder.periods import add_period
from tutti.modules.mitglieder.user_link import attach_user
from tutti.modules.noten.api import SetlistInput, create_setlist
from tutti.modules.noten.catalog.service import ScoreSetInUseError, remove_score_set
from tutti.modules.noten.forscore_sync import api as forscore_sync
from tutti.modules.noten.loans import LOAN_KIND as SCORE_LOANS
from tutti.modules.noten.scores.receipt import remove_receipt, replace_receipt
from tutti.modules.noten.scores.service import ScoreSetGoneError, add_score_file
from tutti.modules.noten.setlists.service import EntryDraft, InvalidEntryError, replace_entries
from tutti.modules.noten.setlists.templates import save_as_template
from tutti.modules.noten.setlists.types import SetlistTypeError, delete_type, setlist_types
from tutti.modules.organisation import (
    bring,
    bring_slip_api,
    bring_slips,
    cash,
    documents,
    module_links,
    shifts,
)
from tutti.modules.organisation.helpers import (
    PersonValues,
    RequestValues,
    add_members,
    add_register_people,
    add_requests,
    create_person,
    delete_person,
    delete_request,
    update_person,
    update_request,
)
from tutti.modules.organisation.plan_templates import shift_project, shift_project_to
from tutti.modules.organisation.register_link import link
from tutti.modules.organisation.service import (
    DependencyKind,
    DependencyRef,
    Person,
    PlanningError,
    ProjectValues,
    delete_project,
    project_dependencies,
    set_dependencies,
    set_project_status,
    update_project,
)
from tutti.quotas.usage import lock_counter
from tutti.seed.samples import forscore_export

# One worker for all of them, they share the migrated template
pytestmark = pytest.mark.xdist_group("races")

SLUG = "beispiel"
MORNING = datetime(TODAY.year, TODAY.month, TODAY.day, 8, tzinfo=UTC)


@pytest.fixture
def factory(database_url: str, settings: Settings) -> Iterator[sessionmaker]:
    """Gives sessions that really commit, on a database only this test has.

    A request that waits for a lock gives up after a while, so a mistake fails the test and does
    not hold up the run.

    :param database_url: URL of the test database; the own one gets a suffix.
    :param settings: Settings of the app, some services find them at the session.
    :return: Iterator yielding the factory, the database is dropped afterwards.
    """
    url = make_url(database_url)
    own = url.set(database=f"{url.database}_race")
    recreate_migrated_database(database_url, own.render_as_string(hide_password=False))
    engine = create_engine(own, connect_args={"options": "-c lock_timeout=20s"})
    yield sessionmaker(engine, expire_on_commit=False, info={SETTINGS: settings})
    engine.dispose()
    maintenance = create_engine(url.set(database="postgres"), isolation_level="AUTOCOMMIT")
    with maintenance.connect() as connection:
        connection.execute(text(f'DROP DATABASE IF EXISTS "{own.database}" WITH (FORCE)'))
    maintenance.dispose()


def make_club(db: Session, *modules: str) -> tuple[Group, User]:
    """Creates the group with a member who has every right.

    :param db: Database session, committed.
    :param modules: Modules to switch on.
    :return: The group and the member.
    """
    group = make_group(db, SLUG, "Stadtkapelle Beispielstadt")
    group.enabled_modules = [*{*group.enabled_modules, *modules}]
    user = make_user(db, "Iris Beispiel")
    add_member(db, group, user, Role.EDITOR)
    return group, user


def context(db: Session, user_id: uuid.UUID) -> GroupContext:
    """Loads the group as a request of its own does.

    :param db: Session of the request.
    :param user_id: Who asks.
    :return: The group context.
    """
    return load_group_context(SLUG, db.get_one(User, user_id), db)


# --- Lending ------------------------------------------------------------------------------------


@pytest.mark.parametrize("what", ["score_set", "item"])
def test_one_thing_is_lent_only_once(factory: sessionmaker, what: str) -> None:
    """Two people hand out the same score set or instrument; the second one is told."""
    with factory() as db:
        group, user = make_club(db, "inventar")
        made = make_score_set(db, group) if what == "score_set" else make_inventory_item(db, group)
        thing, keeper = made.id, user.id
    kind = SCORE_LOANS if what == "score_set" else ITEM_LOANS

    def lend(name: str) -> Callable[[Session], Loan]:
        """Builds the request that lends it.

        :param name: Who gets it.
        :return: The request.
        """
        return lambda db: issue_loan(db, context(db, keeper), kind, thing, recipient=name)

    first, second = race(factory, lend("Anna Beispiel"), lend("Bernd Muster"))

    assert isinstance(second, AlreadyLentError)
    with factory() as db:
        assert db.scalars(select(Loan.id)).all() == [first.id]


@pytest.mark.parametrize("quantity", [1, 5])
@pytest.mark.parametrize("issues_first", [True, False])
def test_the_inventory_is_not_switched_off_while_a_partner_issues(
    factory: sessionmaker, issues_first: bool, quantity: int
) -> None:
    """A shared item goes out at the moment its group switches the module off (#1110)."""
    with factory() as db:
        partner, user = make_club(db, "inventar")
        owner = make_group(db, "stadt", "Stadtkapelle Beispielstadt", account=partner.account)
        owner.enabled_modules = [*owner.enabled_modules, "inventar"]
        item = make_inventory_item(db, owner, "Tuba", quantity=quantity)
        set_grant(db, owner, partner.id, ShareLevel.ISSUE)
        db.commit()

    def issue(db: Session) -> Loan:
        """Lets the partner group hand the item out."""
        ctx = context(db, user.id)
        return issue_loan(db, ctx, ITEM_LOANS, item.id, recipient="Max Muster")

    def switch_off(db: Session) -> list[str]:
        """Switches the inventory of the owning group off."""
        return switch_modules(db, db.get_one(Group, owner.id), ["noten"])

    first, second = (issue, switch_off) if issues_first else (switch_off, issue)
    _, outcome = race(factory, first, second)

    assert isinstance(outcome, ModuleNeededError if issues_first else LoanError), outcome


@pytest.mark.parametrize("moving", ["owner", "partner"])
@pytest.mark.parametrize("start", ["issued", "locked", "moved"])
def test_a_group_does_not_move_while_a_partner_issues(
    factory: sessionmaker, start: str, moving: str
) -> None:
    """A shared item goes out at the moment one of the two groups leaves the account (#1189).

    It is issued already, or the move has only taken its locks, or it has moved the group.
    """
    with factory() as db:
        partner, user = make_club(db, "inventar")
        owner = make_group(db, "stadt", "Stadtkapelle Beispielstadt", account=partner.account)
        owner.enabled_modules = [*owner.enabled_modules, "inventar"]
        item = make_inventory_item(db, owner, "Tuba")
        set_grant(db, owner, partner.id, ShareLevel.ISSUE)
        target = create_account(db, "Anderer Verein", [user])
        db.commit()
        leaving = {"owner": owner.id, "partner": partner.id}[moving]

    def issue(db: Session) -> Loan:
        """Lets the partner group hand the item out.

        :param db: Session of the request.
        :return: The loan.
        """
        return issue_loan(db, context(db, user.id), ITEM_LOANS, item.id, recipient="Max Muster")

    def move(db: Session) -> None:
        """Moves the group to the other account.

        :param db: Session of the request.
        """
        move_group(db, db.get_one(Group, leaving), db.get_one(Account, target.id))

    if start == "issued":
        _, outcome = race(factory, issue, move)
    elif start == "moved":
        _, outcome = race(factory, move, issue)
    else:
        _, outcome = race(
            factory, lambda db: _lock_moved(db, db.get_one(Group, leaving)), issue, then=move
        )

    assert isinstance(outcome, AccountError if start == "issued" else LoanError), outcome


@pytest.mark.parametrize(
    ("change", "gives"),
    [("renamed", True), ("switched_on", True), ("switched_off", True), ("switched_off", False)],
)
def test_a_group_and_its_partners_are_locked_in_order(
    factory: sessionmaker, change: str, gives: bool
) -> None:
    """The apps of the partner groups sync in full when a group changes (#1204).

    So its row is not enough: somebody else holds the partner group already and wants the changed
    one next, as groups are locked by id.
    """
    with factory() as db:
        one, _user = make_club(db, "inventar")
        two = make_group(db, "stadt", "Stadtkapelle Beispielstadt", account=one.account)
        partner, changed = sorted((one, two), key=lambda group: group.id)
        two.enabled_modules = [*two.enabled_modules, "inventar"]
        owner, receiver = (changed, partner) if gives else (partner, changed)
        make_inventory_item(db, owner, "Tuba")
        set_grant(db, owner, receiver.id, ShareLevel.READ)
        if change == "switched_on":
            changed.enabled_modules = [key for key in changed.enabled_modules if key != "inventar"]
        db.commit()
        partner_id, changed_id = partner.id, changed.id

    def save(db: Session) -> None:
        """Saves the settings of the group.

        :param db: Session of the request.
        """
        group = db.get_one(Group, changed_id)
        if change == "renamed":
            group.name = "Stadtorchester Beispielstadt"
            db.flush()
        else:
            switch_modules(db, group, ["noten"] + ["inventar"] * (change == "switched_on"))

    _, outcome = race(
        factory,
        lambda db: lock_groups(db, [partner_id]),
        save,
        then=lambda db: lock_groups(db, [changed_id]),
    )

    assert not isinstance(outcome, Exception), outcome


def test_saving_the_modules_does_not_block_a_change_of_the_leading_group(
    factory: sessionmaker, settings: Settings
) -> None:
    """Both lock the entry of the leading group first and the group second."""
    settings.quotas_enabled = True
    with factory() as db:
        group, _user = make_club(db, "inventar")
        books = module_of("buchhaltung")
        switch_modules(db, group, [*group.enabled_modules, books.key])
        profile = QuotaProfile(name="Klein", modules=["noten", books.key])
        db.add(profile)
        db.flush()
        group.account.quota_profile_id = profile.id
        db.commit()
        group_id = group.id

    def save(db: Session) -> list[str]:
        """Saves the settings, the profile has dropped the inventory.

        :param db: Session of the request.
        :return: The modules refused.
        """
        return save_modules(settings, db, db.get_one(Group, group_id), ["noten", books.key])

    _first, second = race(
        factory,
        lambda db: claim(db, db.get_one(Group, group_id), books),
        save,
        then=lambda db: lock_groups(db, [group_id]),
    )

    assert second == []


def test_saving_the_modules_waits_for_a_move_without_blocking_it(
    factory: sessionmaker, settings: Settings
) -> None:
    """The move gives up what the group leads; the save waits before it claims it (#1100)."""
    with factory() as db:
        group, user = make_club(db, "inventar")
        books = module_of("buchhaltung")
        switch_modules(db, group, [*group.enabled_modules, books.key])
        make_group(db, "stadt", "Stadtkapelle Beispielstadt", account=group.account)
        target = create_account(db, "Anderer Verein", [user])
        db.commit()
        group_id, target_id = group.id, target.id

    def move(db: Session) -> None:
        """Moves the group to the other account.

        :param db: Session of the request.
        """
        move_group(db, db.get_one(Group, group_id), db.get_one(Account, target_id))

    def begin(db: Session) -> None:
        """Takes the locks a move takes before it changes anything, in its order.

        :param db: Session of the request.
        """
        group = db.get_one(Group, group_id)
        lock_for_move(db, group.account_id)
        _lock_moved(db, group)

    _first, second = race(
        factory,
        begin,
        lambda db: save_modules(settings, db, db.get_one(Group, group_id), ["noten", books.key]),
        then=move,
    )

    assert isinstance(second, GroupMovedError), second


def test_a_stock_never_gives_out_more_than_it_has(factory: sessionmaker) -> None:
    """Five stands, two people take three each at once: the second one gets none."""
    with factory() as db:
        group, user = make_club(db, "inventar")
        stands, keeper = make_inventory_item(db, group, "Notenständer", quantity=5).id, user.id

    def take(name: str) -> Callable[[Session], Loan]:
        """Builds the request that lends three of them.

        :param name: Who gets them.
        :return: The request.
        """
        return lambda db: issue_loan(
            db, context(db, keeper), ITEM_LOANS, stands, recipient=name, quantity=3
        )

    _first, second = race(factory, take("Anna Beispiel"), take("Bernd Muster"))

    assert isinstance(second, LoanError)
    with factory() as db:
        assert db.scalar(select(func.sum(Loan.quantity))) == 3


def test_a_loan_is_returned_once(factory: sessionmaker) -> None:
    """Both take the same loan back; the second one hears that it is done."""
    with factory() as db:
        group, user = make_club(db, "inventar")
        stands, keeper = make_inventory_item(db, group, "Notenständer", quantity=5).id, user.id
        loan = issue_loan(
            db, context(db, keeper), ITEM_LOANS, stands, recipient="Anna Beispiel", quantity=3
        )
        db.commit()
        loan_id = loan.id

    def take_back(db: Session) -> Loan:
        """Takes everything back.

        :param db: Session of the request.
        :return: The closed loan.
        """
        ctx = context(db, keeper)
        return return_loan(db, ctx, loan_in_group(db, ctx, loan_id)[0])

    _first, second = race(factory, take_back, take_back)

    assert isinstance(second, LoanError) and second.api_code == "already_done"
    with factory() as db:
        assert db.scalars(select(Loan.id)).all() == [loan_id]


def test_a_count_keeps_two_scanners_apart(factory: sessionmaker) -> None:
    """Two people scan the same instrument and finish the same count; each counts once."""
    with factory() as db:
        group, user = make_club(db, "inventar")
        number, keeper = make_inventory_item(db, group).number, user.id
        count_id = counts.start_count(db, group, keeper, None, None).id
        db.commit()

    def scan(db: Session) -> str:
        """Checks the instrument off.

        :param db: Session of the request.
        :return: How it went.
        """
        return counts.scan(db, db.get_one(InventoryCount, count_id), number, keeper)[1]

    def finish(db: Session) -> InventoryCount:
        """Finishes the count.

        :param db: Session of the request.
        :return: The count.
        """
        return counts.finish_count(db, db.get_one(InventoryCount, count_id), keeper)

    assert race(factory, scan, scan) == ("found", "already")
    _first, second = race(factory, finish, finish)

    assert isinstance(second, InventoryError)


# --- Score sets --------------------------------------------------------------------------------


def held(request: Callable[[Session], Any]) -> Callable[[Session], Any]:
    """Keeps a request that commits by itself from doing so, to let it be the first of a race.

    :param request: The request.
    :return: The same request; ``race`` commits it.
    """

    def run(db: Session) -> Any:
        """Runs it with every commit turned into a flush.

        :param db: Session of the request.
        :return: The answer of the request.
        """
        with patch.object(db, "commit", db.flush):
            return request(db)

    return run


@pytest.fixture
def score_requests(factory: sessionmaker, settings: Settings) -> dict[str, Callable]:
    """Builds the requests that meet at one score set.

    :param factory: Sessions of the own database.
    :param settings: Settings of the app.
    :return: ``lend``, ``delete``, ``list`` (into a setlist), ``forscore`` (into a new setlist),
        ``template`` (the same from a template), ``upload``, ``receipt`` and ``no_receipt``.
    """
    with factory() as db:
        group, user = make_club(db)
        piece, setlist = make_score_set(db, group).id, make_setlist(db, group).id
        draft = make_setlist(db, group)
        add_piece_entry(db, draft, db.get_one(ScoreSet, piece))
        template = save_as_template(db, draft, "Vorlage").id
        db.delete(draft)
        db.commit()
        group_id, account_id, keeper = group.id, group.account_id, user.id

    def lend(db: Session) -> Loan:
        """Lends the score set.

        :param db: Session of the request.
        :return: The loan.
        """
        return issue_loan(db, context(db, keeper), SCORE_LOANS, piece, recipient="Anna Beispiel")

    def delete(db: Session) -> None:
        """Deletes the score set.

        :param db: Session of the request.
        """
        remove_score_set(db, settings, db.get_one(Group, group_id), db.get_one(ScoreSet, piece))

    def into_setlist(db: Session) -> None:
        """Puts the score set into a setlist that was just made.

        :param db: Session of the request.
        """
        draft = EntryDraft(SetlistEntryKind.PIECE, score_set_id=piece)
        replace_entries(db, db.get_one(Setlist, setlist), [draft])

    def forscore(db: Session) -> None:
        """Takes over a forScore setlist with the piece, through the API.

        :param db: Session of the request.
        """
        title = db.get_one(ScoreSet, piece).piece.title
        line = {"title": title, "file_path": "a.pdf"}
        body = forscore_sync.SyncRequest(
            source={
                "kind": "setlist",
                "files": [line],
                "setlists": [{"name": "Konzert", "items": [line]}],
            },
            setlists=[0],
            dry_run=False,
        )
        with patch.object(forscore_sync, "enforce"):
            forscore_sync.run_sync(SimpleNamespace(), context(db, keeper), db, body)

    def from_template(db: Session) -> None:
        """Creates a setlist from the template with the piece, through the API.

        :param db: Session of the request.
        """
        body = SetlistInput(name="Konzert", kind="event", template_id=template)
        create_setlist(context(db, keeper), db, body)

    def upload(db: Session) -> None:
        """Adds a part.

        :param db: Session of the request.
        """
        group, score_set = db.get_one(Group, group_id), db.get_one(ScoreSet, piece)
        user = db.get_one(User, keeper)
        part = io.BytesIO(make_pdf())
        add_score_file(db, settings, group, score_set, user, part, None, None, None)

    def receipt(db: Session) -> None:
        """Stores a receipt, or replaces the one there is.

        :param db: Session of the request.
        """
        score_set = db.get_one(ScoreSet, piece)
        replace_receipt(db, settings, account_id, score_set, io.BytesIO(make_pdf()), "beleg.pdf")

    def no_receipt(db: Session) -> None:
        """Deletes the receipt.

        :param db: Session of the request.
        """
        remove_receipt(db, settings, account_id, db.get_one(ScoreSet, piece))

    return {
        "lend": lend,
        "delete": delete,
        "list": into_setlist,
        "forscore": forscore,
        "template": from_template,
        "upload": upload,
        "receipt": receipt,
        "no_receipt": no_receipt,
    }


def stored_files(settings: Settings) -> list[str]:
    """Lists the files in the store.

    :param settings: Settings naming the directory.
    :return: Their names.
    """
    return [path.name for path in settings.data_dir.rglob("*") if path.is_file()]


@pytest.mark.parametrize("use", ["lend", "list", "forscore", "template"])
def test_a_score_set_in_use_is_not_deleted_at_the_same_moment(
    factory: sessionmaker, score_requests: dict[str, Callable], use: str
) -> None:
    """While it goes out or into a setlist somebody deletes it: the deletion is refused."""
    _first, second = race(factory, held(score_requests[use]), score_requests["delete"])

    assert isinstance(second, ScoreSetInUseError)
    with factory() as db:
        assert db.scalar(select(func.count(ScoreSet.id))) == 1


@pytest.mark.parametrize(
    ("use", "refusal"),
    [("lend", LoanError), ("list", InvalidEntryError), ("template", HTTPException)],
)
def test_a_deleted_score_set_is_not_used_any_more(
    factory: sessionmaker,
    score_requests: dict[str, Callable],
    use: str,
    refusal: type[Exception],
) -> None:
    """Who lends it or lists it while it is being deleted hears that it is gone."""
    _first, second = race(factory, held(score_requests["delete"]), score_requests[use])

    assert isinstance(second, refusal)
    assert getattr(second, "status_code", 422) == 422
    with factory() as db:
        assert db.scalar(select(func.count(Loan.id))) == 0
        assert db.scalar(select(func.count(SetlistEntry.id))) == 0


def test_a_deleted_score_set_becomes_a_hint_of_the_forscore_setlist(
    factory: sessionmaker, score_requests: dict[str, Callable]
) -> None:
    """The comparison waits for the deletion, then the piece is one Tutti does not have."""
    _first, second = race(factory, held(score_requests["delete"]), score_requests["forscore"])

    assert second is None
    with factory() as db:
        kinds = db.scalars(select(SetlistEntry.kind)).all()
    assert kinds == [SetlistEntryKind.HEADING]


def test_a_forscore_setlist_does_not_take_a_type_that_is_being_deleted(
    factory: sessionmaker, settings: Settings
) -> None:
    """The upload waits for the group before it reads the first type of the setlists."""
    with factory() as db:
        group, user = make_club(db)
        first, left = (kind.id for kind in setlist_types(db, group)[:2])
        db.commit()
        group_id, keeper = group.id, user.id
    line = {"Title": "Erster Teil", "FilePath": "", "Identifier": "fs-0", "Placeholder": 1}
    export = read_setlist_export(forscore_export([line], []), "Konzert")

    def delete(db: Session) -> None:
        """Deletes the first type.

        :param db: Session of the request.
        """
        delete_type(db, db.get_one(SetlistType, first))

    def upload(db: Session) -> None:
        """Uploads the export.

        :param db: Session of the request.
        """
        import_setlist_export(db, settings, group_id, keeper, export)

    _first, second = race(factory, delete, upload)

    assert second is None
    with factory() as db:
        assert db.scalars(select(Setlist.type_id)).all() == [left]


def test_a_type_is_not_deleted_while_a_setlist_takes_it(factory: sessionmaker) -> None:
    """The deletion waits for the group before it counts, so it says that the type is in use."""
    with factory() as db:
        group, user = make_club(db)
        kind = setlist_types(db, group)[0].id
        db.commit()
        keeper = user.id

    def create(db: Session) -> None:
        """Creates a setlist of the first type, through the API.

        :param db: Session of the request.
        """
        create_setlist(context(db, keeper), db, SetlistInput(name="Konzert", kind="event"))

    def delete(db: Session) -> None:
        """Deletes the first type.

        :param db: Session of the request.
        """
        delete_type(db, db.get_one(SetlistType, kind))

    _first, second = race(factory, held(create), delete)

    assert isinstance(second, SetlistTypeError)
    assert second.api_code == "in_use"


@pytest.mark.parametrize("what", ["sync", "import"])
def test_new_values_of_a_shared_piece_lock_every_group_in_one_go(
    factory: sessionmaker, settings: Settings, what: str
) -> None:
    """Two groups play one piece; its values change while the other group is busy with both."""
    with factory() as db:
        clubs = [make_group(db, slug) for slug in ("beispielstadt", "musterhausen")]
        # Groups are locked by id: the request comes from the one that is locked last
        lower, own = sorted(clubs, key=lambda club: club.id)
        user = make_user(db, "Iris Beispiel")
        add_member(db, own, user, Role.EDITOR)
        score_set = make_score_set(db, lower, "Beispielmarsch")
        target = make_score_set(db, own, piece=score_set.piece).id
        lower_id, own_id, slug, keeper = lower.id, own.id, own.slug, user.id
        job = create_job(
            db,
            settings,
            own_id,
            keeper,
            "marsch.pdf",
            io.BytesIO(make_pdf()),
            source_metadata={"title": "Beispielmarsch", "tempo_bpm": 116},
        )
        job.status = ImportJobStatus.DONE
        trumpet = db.scalars(select(Instrument.id).where(Instrument.name == "Trompete")).one()
        db.commit()
        job_id = job.id

    def sync(db: Session) -> None:
        """Takes the tempo over from forScore, through the API.

        :param db: Session of the request.
        """
        body = forscore_sync.SyncRequest(
            source={
                "kind": "backup",
                "files": [{"title": "Beispielmarsch", "file_path": "a.pdf", "tempo_bpm": 116}],
                "setlists": [],
            },
            setlists=[],
            dry_run=False,
        )
        ctx = load_group_context(slug, db.get_one(User, keeper), db)
        with patch.object(forscore_sync, "enforce"):
            forscore_sync.run_sync(SimpleNamespace(), ctx, db, body)

    def confirm_job(db: Session) -> None:
        """Confirms the import of a part, its PDF brings the tempo.

        :param db: Session of the request.
        """
        data = ConfirmInput(target_score_set_id=target, parts=[PartInput(trumpet, "1", [1])])
        confirm_import(db, settings, db.get_one(ImportJob, job_id), data)

    _first, second = race(
        factory,
        lambda db: lock_groups(db, [lower_id]),
        sync if what == "sync" else confirm_job,
        then=lambda db: lock_groups(db, [own_id]),
    )

    assert second is None
    with factory() as db:
        assert db.get_one(ScoreSet, target).piece.tempo_bpm == 116


@pytest.mark.parametrize("what", ["upload", "receipt", "setlist", "import", "logo"])
def test_a_storage_limit_and_a_deletion_do_not_block_each_other(
    factory: sessionmaker, score_requests: dict[str, Callable], settings: Settings, what: str
) -> None:
    """Both take the group before the storage counter, else one of them ends in an error."""
    settings.quotas_enabled = True
    with factory() as db:
        group = db.scalars(select(Group).where(Group.slug == SLUG)).one()
        limit = QuotaProfile(name="Klein", max_storage_bytes=10_000_000, max_import_pages_month=99)
        db.add(limit)
        db.flush()
        group.account.quota_profile_id = limit.id
        user = db.scalars(select(User).where(User.display_name == "Iris Beispiel")).one()
        doomed = make_score_set(db, group, "Abendlied")
        add_score_file(db, settings, group, doomed, user, io.BytesIO(make_pdf()), None, None, None)
        doomed_id, group_id, keeper = doomed.id, group.id, user.id
    line = {"Title": "Erster Teil", "FilePath": "", "Identifier": "fs-0", "Placeholder": 1}
    export = read_setlist_export(forscore_export([line], []), "Konzert")

    def logo(db: Session) -> None:
        """Replaces the logo of the group.

        :param db: Session of the request.
        """
        picture = signature()
        replace_logo(
            db, settings, db.get_one(Group, group_id), db.get_one(User, keeper), picture, "a.png"
        )

    def job(db: Session) -> None:
        """Uploads a PDF for the import.

        :param db: Session of the request.
        """
        create_job(db, settings, group_id, keeper, "a.pdf", io.BytesIO(make_pdf()))

    def setlist(db: Session) -> None:
        """Uploads a setlist from forScore.

        :param db: Session of the request.
        """
        import_setlist_export(db, settings, group_id, keeper, export)

    def delete(db: Session) -> None:
        """Deletes the other score set, its file gives the space back.

        :param db: Session of the request.
        """
        group, score_set = db.get_one(Group, group_id), db.get_one(ScoreSet, doomed_id)
        held(lambda db: remove_score_set(db, settings, group, score_set))(db)

    request = {**score_requests, "setlist": setlist, "import": job, "logo": logo}[what]
    _first, second = race(factory, lambda db: lock_groups(db, [group_id]), request, then=delete)

    assert not isinstance(second, Exception), second
    with factory() as db:
        assert db.get(ScoreSet, doomed_id) is None


def test_a_slip_picture_is_replaced_while_it_is_removed(
    factory: sessionmaker, settings: Settings
) -> None:
    """Both take the template before the storage counter."""
    settings.quotas_enabled = True
    with factory() as db:
        group, user = make_club(db, "organisation")
        limit = QuotaProfile(name="Klein", max_storage_bytes=10_000_000)
        template = PlanningBringSlipTemplate(group_id=group.id, name="Kuchen")
        db.add_all([limit, template])
        db.flush()
        group.account.quota_profile_id = limit.id
        db.commit()
        account_id, template_id, keeper = group.account_id, template.id, user.id
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(settings=settings)))

    def upload(db: Session) -> None:
        """Uploads a picture, through the API.

        :param db: Session of the request.
        """
        template = db.get_one(PlanningBringSlipTemplate, template_id)
        file = SimpleNamespace(file=signature())
        with patch.object(bring_slip_api, "enforce"):
            bring_slip_api.upload_image_api(request, context(db, keeper), db, template, file)

    def remove(db: Session) -> None:
        """Writes the template without its picture, as removing it does first.

        :param db: Session of the request.
        """
        db.get_one(PlanningBringSlipTemplate, template_id).title = "Neu"

    _first, second = race(
        factory, remove, upload, then=lambda db: lock_counter(db, account_id, QuotaMetric.STORAGE)
    )

    assert second is None


@pytest.mark.parametrize("what", ["picture", "example", "document"])
def test_an_upload_of_the_planning_takes_the_group_first(
    factory: sessionmaker, settings: Settings, what: str
) -> None:
    """The group comes before the rows of the planning and the storage counter (#1213)."""
    settings.quotas_enabled = True
    with factory() as db:
        group, user = make_club(db, "organisation")
        limit = QuotaProfile(name="Klein", max_storage_bytes=10_000_000)
        template = PlanningBringSlipTemplate(group_id=group.id, name="Kuchen")
        db.add_all([limit, template])
        db.flush()
        group.account.quota_profile_id = limit.id
        project_id = make_project(db, group, "Sommerfest", event_starts_on=FEST).id
        db.commit()
        group_id, account_id, template_id = group.id, group.account_id, template.id
        keeper = user.id
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(settings=settings)))

    def upload(db: Session) -> None:
        """Uploads a picture or a document, or creates the example, which has a picture.

        :param db: Session of the request.
        """
        ctx = context(db, keeper)
        if what == "document":
            project, kind = db.get_one(PlanningProject, project_id), AttachmentKind.DOCUMENT
            documents.add_document(db, settings, project, kind, make_pdf(), "plan.pdf")
        elif what == "example":
            bring_slip_api.create_example_api(request, ctx, db)
        else:
            template = db.get_one(PlanningBringSlipTemplate, template_id)
            file = SimpleNamespace(file=signature())
            with patch.object(bring_slip_api, "enforce"):
                bring_slip_api.upload_image_api(request, ctx, db, template, file)

    def change(db: Session) -> None:
        """Changes the template and gives space back, holding the group already.

        :param db: Session of the request.
        """
        db.get_one(PlanningBringSlipTemplate, template_id).title = "Neu"
        db.flush()
        lock_counter(db, account_id, QuotaMetric.STORAGE)

    _first, second = race(factory, lambda db: lock_groups(db, [group_id]), upload, then=change)

    assert second is None


def test_a_score_set_deleted_twice_is_just_gone(
    factory: sessionmaker, score_requests: dict[str, Callable]
) -> None:
    """Both press delete; the second one gets no error for something that is done."""
    delete = score_requests["delete"]

    assert race(factory, held(delete), delete) == (None, None)


@pytest.mark.parametrize("what", ["upload", "receipt"])
def test_a_file_for_a_deleted_score_set_is_not_kept(
    factory: sessionmaker, score_requests: dict[str, Callable], settings: Settings, what: str
) -> None:
    """Who adds a part or a receipt is told that the score set is gone."""
    _first, second = race(factory, held(score_requests["delete"]), score_requests[what])

    assert isinstance(second, ScoreSetGoneError)
    assert stored_files(settings) == []


def test_a_receipt_replaced_while_it_is_deleted_leaves_no_file(
    factory: sessionmaker, score_requests: dict[str, Callable], settings: Settings
) -> None:
    """The deletion takes the new receipt with it, not the name it had read before."""
    with factory() as db:
        score_requests["receipt"](db)

    race(factory, held(score_requests["receipt"]), score_requests["no_receipt"])

    assert stored_files(settings) == []


# --- Bookkeeping --------------------------------------------------------------------------------


def test_two_receipts_get_two_numbers(
    factory: sessionmaker, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Receipts for two donors at once are numbered one after the other, without a gap."""
    with factory() as db:
        books = make_donation_books(db, settings, monkeypatch)
        kim = join(books, "Kim Muster", "kassier").id
        gifts = [
            give(books, make_donor(books, db.get_one(User, kim), name)).id
            for name in ("Erika Beispiel", "Emil Beispiel")
        ]
    first, second = race(
        factory, *(issue_receipt(settings, books.group.id, gift, kim) for gift in gifts)
    )

    assert [first.number, second.number] == [1, 2]


def test_a_donation_is_confirmed_once(
    factory: sessionmaker, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Two receipts for one donation would let it be deducted twice."""
    with factory() as db:
        books = make_donation_books(db, settings, monkeypatch)
        kim = join(books, "Kim Muster", "kassier").id
        gift = give(books, make_donor(books, db.get_one(User, kim))).id
    issue = issue_receipt(settings, books.group.id, gift, kim)

    _first, second = race(factory, issue, issue)

    assert isinstance(second, AccountingError) and second.status == 409
    with factory() as db:
        assert db.scalar(select(func.count(AccountingDonationReceipt.id))) == 1


def issue_receipt(
    settings: Settings, group_id: uuid.UUID, donation_id: uuid.UUID, user_id: uuid.UUID
) -> Callable[[Session], AccountingDonationReceipt]:
    """Builds the request that confirms a donation.

    :param settings: Settings of the app.
    :param group_id: The leading group.
    :param donation_id: The donation.
    :param user_id: The treasurer.
    :return: The request.
    """
    return lambda db: donation_receipts.issue(
        db, settings, db.get_one(Group, group_id), donation_id, db.get_one(User, user_id)
    )


@pytest.mark.parametrize("answer", ["approve", "reject"])
def test_a_claim_is_decided_once(
    factory: sessionmaker, settings: Settings, monkeypatch: pytest.MonkeyPatch, answer: str
) -> None:
    """While one treasurer approves, another one approves or rejects: the first answer stands."""
    with factory() as db:
        books = make_expense_books(db, settings, monkeypatch)
        account_id, ledger = books.group.account_id, books.ledger("68200").id
        kim, toni = (join(books, name, "kassier").id for name in ("Kim Muster", "Toni Muster"))
        claim = hand_in(books, join(books, "Anna Beispiel"))
        claim_id, center = claim.id, claim.cost_center_id
        before = db.scalar(select(func.count(AccountingProposal.id)))

    def approve(user_id: uuid.UUID) -> Callable[[Session], AccountingExpenseClaim]:
        """Builds the request that approves the claim.

        :param user_id: The treasurer.
        :return: The request.
        """
        return lambda db: expenses.approve(
            db, account_id, claim_id, ledger, center, db.get_one(User, user_id)
        )

    def reject(db: Session) -> AccountingExpenseClaim:
        """Rejects the claim.

        :param db: Session of the request.
        :return: The claim.
        """
        return expenses.reject(db, account_id, claim_id, "Doppelt", expenses.OPEN)

    _first, second = race(factory, approve(kim), approve(toni) if answer == "approve" else reject)

    assert isinstance(second, AccountingError) and second.status == 409
    with factory() as db:
        claim = db.get_one(AccountingExpenseClaim, claim_id)
        assert (claim.status, claim.approved_by_id) == (ExpenseStatus.APPROVED, kim)
        # One proposal for the books, not two
        assert db.scalar(select(func.count(AccountingProposal.id))) == before + 1


def second_round(
    send: Callable[[], int], mails: list[str], during: str = ""
) -> Callable[..., None]:
    """Builds a relay that lets another worker do its round while it takes a mail.

    :param send: A round of the other worker.
    :param mails: Takes the address of every mail.
    :param during: The mail to do it at, the first one when left out.
    :return: Replacement for ``send_mail``.
    """

    def take(_settings: Settings, to: str, *_more: Any) -> None:
        """Takes a mail.

        :param to: Address.
        """
        mails.append(to)
        if to == during or (not during and len(mails) == 1):
            send()

    return take


def test_two_workers_send_every_receipt_once(
    factory: sessionmaker, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The second instance takes the receipts the first one is not at."""
    sending = relay(settings)
    with factory() as db:
        books = make_donation_books(db, sending, monkeypatch)
        machine_made(books)
        kim = join(books, "Kim Muster", "kassier")
        for name in ("erika", "emil", "eva"):
            donor = make_donor(books, kim, name.title(), email=f"{name}@example.org")
            receipt = confirm(books, give(books, donor), kim)
            donation_receipts.queue_mail(db, sending, books.group.account_id, receipt.id)
            db.commit()
    mails: list[str] = []

    def work() -> int:
        """Runs a round of a worker.

        :return: Number of mails sent.
        """
        with factory() as db:
            return donation_mail.send_receipt_mails(db, sending, MORNING)

    monkeypatch.setattr(donation_mail, "send_mail", second_round(work, mails))
    work()

    assert sorted(mails) == ["emil@example.org", "erika@example.org", "eva@example.org"]
    with factory() as db:
        states = db.scalars(select(AccountingDonationReceipt.mail_state)).all()
    assert states == [ReceiptMail.SENT] * 3


@pytest.mark.parametrize("during", ["kim@example.org", "anna@example.org"])
def test_two_workers_write_to_everybody_once(
    factory: sessionmaker, settings: Settings, monkeypatch: pytest.MonkeyPatch, during: str
) -> None:
    """Members with news about their claims and the treasurer get one mail each.

    The second worker comes in at the mail to the treasurer or at the first one to a member; then
    the first worker has read the news of the next member already.
    """
    sending = relay(settings)
    with factory() as db:
        books = make_expense_books(db, sending, monkeypatch)
        reachable(books, "Kim Muster", "kim", "kassier")
        for name in ("anna", "bernd"):
            claim = hand_in(books, reachable(books, name.title(), name))
            expenses.ask(db, books.group.account_id, claim.id, "Wofür war das?", None)
            db.commit()
        # One more waits for a decision, that is the mail to the treasurer
        hand_in(books, reachable(books, "Carla", "carla"))
    mails: list[str] = []

    def work() -> int:
        """Runs a round of a worker.

        :return: Number of mails sent.
        """
        with factory() as db:
            return expense_mail.send_expense_mails(db, sending, MORNING)

    monkeypatch.setattr(expense_mail, "send_mail", second_round(work, mails, during))
    work()

    assert sorted(mails) == ["anna@example.org", "bernd@example.org", "kim@example.org"]


def reachable(books: Books, name: str, address: str, *roles: str) -> User:
    """Creates a member with a known address.

    :param books: The books.
    :param name: Display name.
    :param address: First part of the address.
    :param roles: Further standard roles.
    :return: The user.
    """
    user = join(books, name, *roles)
    user.email = f"{address}@example.org"
    books.db.commit()
    return user


def test_a_new_key_keeps_an_iban_changed_meanwhile(
    factory: sessionmaker, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The keys are changed while the app runs: what a member just entered must not get lost."""
    with factory() as db:
        books = make_expense_books(db, settings, monkeypatch)
        anna = join(books, "Anna Beispiel")
        claim_id, anna_id, account_id = hand_in(books, anna).id, anna.id, books.group.account_id
        # Alone with its claim: waiting for the bank account first would hide a claim read too early
        for money in db.scalars(select(AccountingMoneyAccount)):
            money.iban_token = money.iban_hint = ""
        db.commit()
    settings.data_encryption_key_previous = settings.data_encryption_key
    settings.data_encryption_key = SecretStr(data_crypto.new_key())

    def change(db: Session) -> None:
        """Gives the claim another IBAN.

        :param db: Session of the request.
        """
        claim = db.get_one(AccountingExpenseClaim, claim_id)
        values = replace(expenses.values_of(claim), iban=SHOP_IBAN)
        member = db.get_one(User, anna_id)
        expenses.change(db, settings, account_id, claim_id, values, member=member)

    # Once it is its turn the claim already has the new key
    assert race(factory, change, lambda db: data_crypto.rekey(db, settings)) == (None, 0)

    settings.data_encryption_key_previous = SecretStr("")
    with factory() as db:
        claim = db.get_one(AccountingExpenseClaim, claim_id)
        assert data_crypto.decrypt(settings, claim.iban_token) == SHOP_IBAN


# --- Events -------------------------------------------------------------------------------------


def test_two_confirmations_close_a_register(factory: sessionmaker, settings: Settings) -> None:
    """Both confirm at once: the second one sees the first and closes the register."""
    with factory() as db:
        fest = make_festival(db, settings)
        register = fest.register()
        fest.count(register)
        register_id, version = register.id, register.version
        people = (fest.counter.user_id, fest.manager.user_id)

    def agree(user_id: uuid.UUID) -> Callable[[Session], bool]:
        """Builds the request that confirms the figures.

        :param user_id: Who confirms.
        :return: The request.
        """
        return lambda db: cash.confirm(
            db,
            context(db, user_id),
            settings,
            db.get_one(PlanningCashRegister, register_id),
            version,
        )

    assert race(factory, *(agree(user_id) for user_id in people)) == (False, True)
    with factory() as db:
        register = db.get_one(PlanningCashRegister, register_id)
        assert register.status == CashRegisterStatus.CLOSED
        assert {each.user_id for each in register.confirmations} == set(people)


def test_an_assistant_sees_a_register_that_was_just_closed(
    factory: sessionmaker, settings: Settings
) -> None:
    """The second one confirms while an assistant deletes the project; the register counts."""
    with factory() as db:
        fest = make_festival(db, settings)
        register = fest.register()
        fest.count(register)
        assert not fest.confirm(register, fest.counter)
        register_id, project_id, version = register.id, fest.project.id, register.version
        manager_id = fest.manager.user_id

    def close(db: Session) -> bool:
        """Confirms as the second member.

        :param db: Session of the request.
        :return: Whether that closed the register.
        """
        register = db.get_one(PlanningCashRegister, register_id)
        return cash.confirm(db, context(db, manager_id), settings, register, version)

    def delete_it(db: Session) -> None:
        """Deletes the project for an assistant.

        :param db: Session of the request.
        """
        project = db.get_one(PlanningProject, project_id)
        delete_project(db, project, file_store(settings), with_cash=True, assistant=True)

    closed, refused = race(factory, close, delete_it)

    assert closed is True
    assert isinstance(refused, HTTPException) and refused.status_code == 403
    with factory() as db:
        register = db.get_one(PlanningCashRegister, register_id)
        assert register.status == CashRegisterStatus.CLOSED


def test_nobody_confirms_figures_that_just_changed(
    factory: sessionmaker, settings: Settings
) -> None:
    """While the change is entered, somebody confirms the old result; that does not count."""
    with factory() as db:
        fest = make_festival(db, settings)
        register = fest.register()
        fest.count(register)
        register_id, version = register.id, register.version
        counter, manager = fest.counter, fest.manager

    def enter_change(db: Session) -> None:
        """Enters the change that was in the register.

        :param db: Session of the request.
        """
        values = cash.CountValues(
            CashCountKind.FLOAT, {5000: 2}, people=[Person(counter.id)], counted_at=EVENING
        )
        register = db.get_one(PlanningCashRegister, register_id)
        cash.save_count(db, context(db, counter.user_id), register, values)

    def agree(db: Session) -> bool:
        """Confirms the figures seen before.

        :param db: Session of the request.
        :return: Whether that closed the register.
        """
        register = db.get_one(PlanningCashRegister, register_id)
        return cash.confirm(db, context(db, manager.user_id), settings, register, version)

    _first, second = race(factory, enter_change, agree)

    assert isinstance(second, PlanningError)
    with factory() as db:
        assert db.get_one(PlanningCashRegister, register_id).confirmations == []


def test_a_helper_is_in_a_shift_once(factory: sessionmaker) -> None:
    """Two planners put the same helper into the same shift."""
    with factory() as db:
        group, _user = make_club(db, "organisation")
        project = make_project(db, group, "Sommerfest", event_starts_on=FEST)
        day = shifts.create_day(db, group, project, shifts.DayValues(FEST))
        area = shifts.create_area(db, group, project, shifts.AreaValues("Kasse"))
        shift = shifts.create_shift(
            db, group, project, shifts.ShiftValues(area.id, day.id, time(18), time(22), needed=2)
        )
        helper = create_person(db, group, PersonValues("Beispiel", "Hanna"))
        db.commit()
        group_id, shift_id, helper_id = group.id, shift.id, helper.id

    def put(db: Session) -> PlanningShiftAssignment:
        """Puts the helper into the shift.

        :param db: Session of the request.
        :return: The place.
        """
        return shifts.add_assignment(
            db,
            db.get_one(Group, group_id),
            db.get_one(PlanningShift, shift_id),
            shifts.AssignmentValues(helper_id),
        )

    _first, second = race(factory, put, put)

    assert isinstance(second, PlanningError)
    with factory() as db:
        assert db.scalar(select(func.count(PlanningShiftAssignment.id))) == 1


# --- Roles --------------------------------------------------------------------------------------


@pytest.mark.parametrize("what", ["day", "area", "category", "register"])
def test_the_second_of_two_equal_forms_is_told(factory: sessionmaker, what: str) -> None:
    """A double click, or two planners with the same day, area or person of the register (#1057).

    Upper and lower case make no second area or category (#1181).
    """
    with factory() as db:
        group, _user = make_club(db, "organisation", "mitglieder")
        project = make_project(db, group, "Sommerfest", event_starts_on=FEST)
        member = RegisterPerson(
            account_id=group.account_id, member_number="1", first_name="Hanna", last_name="Muster"
        )
        helpers = [create_person(db, group, PersonValues("Muster", name)) for name in "AB"]
        there = shifts.create_day(db, group, project, shifts.DayValues(FEST + timedelta(days=1)))
        db.add(member)
        db.commit()
        group_id, project_id, member_id = group.id, project.id, member.id
        there_id = there.id
        helper_ids = [helper.id for helper in helpers]

    def send(helper_id: uuid.UUID, name: str) -> Callable[[Session], Any]:
        """Builds the request.

        :param helper_id: The helper to link.
        :param name: Name of the area or category.
        :return: The request.
        """

        def write(db: Session) -> Any:
            """Adds the day, the area or the category, or links the helper.

            :param db: Session of the request.
            :return: The new row.
            """
            group = db.get_one(Group, group_id)
            project = db.get_one(PlanningProject, project_id)
            if what == "day":
                return shifts.create_day(db, group, project, shifts.DayValues(FEST))
            if what == "area":
                return shifts.create_area(db, group, project, shifts.AreaValues(name))
            if what == "category":
                return bring.create_category(
                    db, group, project, bring.CategoryValues(there_id, name)
                )
            return link(db, group, db.get_one(PlanningPerson, helper_id), member_id)

        return write

    _first, second = race(factory, send(helper_ids[0], "Bar"), send(helper_ids[1], "bar"))

    assert isinstance(second, PlanningError), second
    assert second.api_code == "already_exists"


@pytest.mark.parametrize("what", ["day", "area", "register"])
def test_changing_and_adding_the_same_do_not_block_each_other(
    factory: sessionmaker, what: str
) -> None:
    """One planner turns an entry into what the other one is adding: no deadlock (#1057)."""
    with factory() as db:
        group, _user = make_club(db, "organisation", "mitglieder")
        project = make_project(db, group, "Sommerfest", event_starts_on=FEST)
        member = RegisterPerson(
            account_id=group.account_id, member_number="1", first_name="Hanna", last_name="Muster"
        )
        helper = create_person(db, group, PersonValues("Muster", "Anna"))
        day = shifts.create_day(db, group, project, shifts.DayValues(FEST - timedelta(days=1)))
        area = shifts.create_area(db, group, project, shifts.AreaValues("Bar"))
        db.add(member)
        db.commit()
        group_id, project_id, member_id = group.id, project.id, member.id
        helper_id, day_id, area_id = helper.id, day.id, area.id

    def change(db: Session) -> None:
        """Moves the day, renames the area or links the helper.

        :param db: Session of the request.
        """
        project = db.get_one(PlanningProject, project_id)
        if what == "day":
            day = db.get_one(PlanningShiftDay, day_id)
            shifts.update_day(db, project, day, shifts.DayValues(FEST))
        elif what == "area":
            area = db.get_one(PlanningShiftArea, area_id)
            shifts.update_area(db, project, area, shifts.AreaValues("Kasse"))
        else:
            helper = db.get_one(PlanningPerson, helper_id)
            link(db, db.get_one(Group, group_id), helper, member_id)

    def add(db: Session) -> Any:
        """Adds the same day or area, or takes the same person into the card index.

        :param db: Session of the request.
        :return: What was added.
        """
        group = db.get_one(Group, group_id)
        project = db.get_one(PlanningProject, project_id)
        if what == "day":
            return shifts.create_day(db, group, project, shifts.DayValues(FEST))
        if what == "area":
            return shifts.create_area(db, group, project, shifts.AreaValues("Kasse"))
        return add_register_people(db, group, [member_id], None)

    table = {"day": "planning_shift_days", "area": "planning_shift_areas"}
    _first, second = race(
        factory, change, add, during=f"UPDATE {table.get(what, 'planning_people')} "
    )

    if what == "register":
        # Somebody already in the card index is skipped, not refused
        assert second == []
    else:
        assert isinstance(second, PlanningError), second
        assert second.api_code == "already_exists"


@pytest.mark.parametrize("what", ["link", "shift"])
def test_changing_the_same_entry_twice_goes_through(factory: sessionmaker, what: str) -> None:
    """Editing a helper being linked, moving a project whose day is being changed (#1057)."""
    with factory() as db:
        group, _user = make_club(db, "organisation", "mitglieder")
        project = make_project(db, group, "Sommerfest", kind="project")
        member = RegisterPerson(
            account_id=group.account_id, member_number="1", first_name="Hanna", last_name="Muster"
        )
        helper = create_person(db, group, PersonValues("Muster", "Anna"))
        day = shifts.create_day(db, group, project, shifts.DayValues(FEST))
        db.add(member)
        db.commit()
        group_id, project_id, member_id = group.id, project.id, member.id
        helper_id, day_id = helper.id, day.id

    def edit(db: Session) -> None:
        """Renames the helper, or moves the whole project.

        :param db: Session of the request.
        """
        if what == "link":
            helper = db.get_one(PlanningPerson, helper_id)
            update_person(db, db.get_one(Group, group_id), helper, PersonValues("Muster", "Anne"))
        else:
            shift_project(db, db.get_one(PlanningProject, project_id), 7)

    def change(db: Session) -> None:
        """Links the helper, or names the day.

        :param db: Session of the request.
        """
        if what == "link":
            helper = db.get_one(PlanningPerson, helper_id)
            link(db, db.get_one(Group, group_id), helper, member_id)
        else:
            day = db.get_one(PlanningShiftDay, day_id)
            values = shifts.DayValues(FEST + timedelta(days=1), title="Aufbau")
            shifts.update_day(db, db.get_one(PlanningProject, project_id), day, values)

    table = "planning_people" if what == "link" else "planning_shift_days"

    assert race(factory, edit, change, during=f"UPDATE {table} ") == (None, None)


@pytest.mark.parametrize("what", ["status", "values"])
def test_moving_a_project_and_changing_it_both_count(factory: sessionmaker, what: str) -> None:
    """Whoever moves a project has the group and needs the project; no deadlock (#1057)."""
    with factory() as db:
        group, _user = make_club(db, "organisation")
        project = make_project(db, group, "Sommerfest", event_starts_on=FEST)
        db.commit()
        group_id, project_id = group.id, project.id

    def move(db: Session) -> None:
        """Moves the project by a week.

        :param db: Session of the request.
        """
        shift_project(db, db.get_one(PlanningProject, project_id), 7)

    def change(db: Session) -> None:
        """Confirms the project, or gives it another place.

        :param db: Session of the request.
        """
        project = db.get_one(PlanningProject, project_id)
        if what == "status":
            set_project_status(db, project, ProjectStatus.RUNNING)
        else:
            values = ProjectValues(
                "Sommerfest", location="Festhalle", event_starts_on=FEST, status=project.status
            )
            update_project(db, db.get_one(Group, group_id), project, values)

    _first, second = race(factory, lambda db: lock_groups(db, [group_id]), change, then=move)

    assert second is None
    with factory() as db:
        project = db.get_one(PlanningProject, project_id)
        assert project.event_starts_on == FEST + timedelta(days=7)
        if what == "status":
            assert project.status == ProjectStatus.RUNNING
        else:
            assert project.location == "Festhalle"


@pytest.mark.parametrize("what", ["day", "area"])
def test_changing_and_deleting_do_not_block_each_other(factory: sessionmaker, what: str) -> None:
    """One planner changes a day or an area while the other one deletes it (#1057)."""
    with factory() as db:
        group, _user = make_club(db, "organisation")
        project = make_project(db, group, "Sommerfest", event_starts_on=FEST)
        day = shifts.create_day(db, group, project, shifts.DayValues(FEST))
        area = shifts.create_area(db, group, project, shifts.AreaValues("Bar"))
        db.commit()
        group_id, project_id = group.id, project.id
        table = PlanningShiftDay if what == "day" else PlanningShiftArea
        row_id = day.id if what == "day" else area.id

    def change(db: Session) -> None:
        """Names the day, or renames the area.

        :param db: Session of the request.
        """
        project = db.get_one(PlanningProject, project_id)
        row = db.get_one(table, row_id)
        if what == "day":
            shifts.update_day(db, project, row, shifts.DayValues(FEST, title="Aufbau"))
        else:
            shifts.update_area(db, project, row, shifts.AreaValues("Kasse"))

    def remove(db: Session) -> None:
        """Deletes the day or the area.

        :param db: Session of the request.
        """
        row = db.get_one(table, row_id)
        shifts.delete_day(db, row) if what == "day" else shifts.delete_area(db, row)

    _first, second = race(factory, lambda db: lock_groups(db, [group_id]), remove, then=change)

    assert second is None
    with factory() as db:
        assert db.get(table, row_id) is None


def test_a_day_that_just_got_a_category_stays(factory: sessionmaker) -> None:
    """A category put on the day while somebody deletes it does not go with it (#1181)."""
    with factory() as db:
        group, _user = make_club(db, "organisation")
        project = make_project(db, group, "Sommerfest", event_starts_on=FEST)
        day = shifts.create_day(db, group, project, shifts.DayValues(FEST))
        db.commit()
        group_id, project_id, day_id = group.id, project.id, day.id

    def add(db: Session) -> None:
        """Adds a category to the day.

        :param db: Session of the request.
        """
        project = db.get_one(PlanningProject, project_id)
        values = bring.CategoryValues(day_id, "Kuchen")
        bring.create_category(db, db.get_one(Group, group_id), project, values)

    _first, second = race(
        factory, add, lambda db: shifts.delete_day(db, db.get_one(PlanningShiftDay, day_id))
    )

    assert isinstance(second, PlanningError), second
    assert second.api_code == "in_use"


@pytest.mark.parametrize("what", ["days", "anchor"])
def test_a_project_moved_twice_stays_together(factory: sessionmaker, what: str) -> None:
    """Two planners move the same project: its days and those of its entries stay in step (#1057).

    Two times a week makes two weeks; the same new day twice moves nothing the second time.
    """
    with factory() as db:
        group, _user = make_club(db, "organisation")
        project = make_project(db, group, "Sommerfest", event_starts_on=FEST)
        day = shifts.create_day(db, group, project, shifts.DayValues(FEST))
        task = make_task(db, project, due_on=FEST)
        db.commit()
        project_id, day_id, task_id = project.id, day.id, task.id

    def move(db: Session) -> None:
        """Moves the project by a week, or to the day a week later.

        :param db: Session of the request.
        """
        project = db.get_one(PlanningProject, project_id)
        if what == "days":
            shift_project(db, project, 7)
        else:
            shift_project_to(db, project, FEST + timedelta(days=7))

    _first, second = race(factory, move, move)

    if what == "days":
        assert second is None
    else:
        assert isinstance(second, PlanningError), second
    moved = FEST + timedelta(days=14 if what == "days" else 7)
    with factory() as db:
        assert db.get_one(PlanningProject, project_id).event_starts_on == moved
        assert db.get_one(PlanningShiftDay, day_id).day == moved
        assert db.get_one(PlanningTask, task_id).due_on == moved


@pytest.mark.parametrize(
    "what", ["day", "area", "shift", "category", "pledge", "role", "slip", "reservation"]
)
def test_the_limit_of_a_plan_holds(
    factory: sessionmaker, monkeypatch: pytest.MonkeyPatch, what: str
) -> None:
    """Two planners take the last free place in a plan; the second is refused (#1057, #1181)."""
    with factory() as db:
        group, user = make_club(db, "organisation", "inventar")
        project = make_project(db, group, "Sommerfest", event_starts_on=FEST)
        day = shifts.create_day(db, group, project, shifts.DayValues(FEST))
        area = shifts.create_area(db, group, project, shifts.AreaValues("Kasse"))
        salads = bring.create_category(db, group, project, bring.CategoryValues(day.id, "Salate"))
        item = make_inventory_item(db, group)
        db.commit()
        group_id, project_id, user_id = group.id, project.id, user.id
        day_id, area_id, salads_id, item_id = day.id, area.id, salads.id, item.id
    monkeypatch.setattr(shifts, "MAX_DAYS", 2)
    monkeypatch.setattr(shifts, "MAX_AREAS", 2)
    monkeypatch.setattr(shifts, "MAX_SHIFTS", 1)
    monkeypatch.setattr(shifts, "MAX_ROLES", 1)
    monkeypatch.setattr(bring, "MAX_CATEGORIES", 2)
    monkeypatch.setattr(bring, "MAX_PLEDGES", 1)
    monkeypatch.setattr(bring_slips, "MAX_TEMPLATES", 1)
    monkeypatch.setattr(module_links, "MAX_RESERVATIONS", 1)

    def add(number: int) -> Callable[[Session], Any]:
        """Builds the request.

        :param number: Tells the days and areas apart.
        :return: The request that adds one.
        """

        def write(db: Session) -> Any:
            """Adds the day, the area or whatever else has a limit.

            :param db: Session of the request.
            :return: The new row.
            """
            group = db.get_one(Group, group_id)
            project = db.get_one(PlanningProject, project_id)
            if what == "pledge":
                salads = db.get_one(PlanningBringCategory, salads_id)
                return bring.add_pledge(db, group, salads, bring.PledgeValues(name="Hanna"))
            if what == "role":
                duty = shifts.RoleValues(day_id, ShiftRoleKind.FIRST, role="Schlüssel")
                return shifts.create_role(db, group, project, duty)
            if what == "slip":
                sheet = bring_slips.SlipTemplateValues(f"Zettel {number}")
                return bring_slips.create_slip_template(db, group, sheet)
            if what == "reservation":
                wanted = module_links.ReservationValues(ITEM_LOANS.key, item_id, FEST, FEST)
                return module_links.create_reservation(db, context(db, user_id), project, wanted)
            if what == "day":
                values = shifts.DayValues(FEST + timedelta(days=number))
                return shifts.create_day(db, group, project, values)
            if what == "shift":
                times = shifts.ShiftValues(area_id, day_id, time(18), time(18 + number))
                return shifts.create_shift(db, group, project, times)
            if what == "category":
                entered = bring.CategoryValues(day_id, f"Kuchen {number}")
                return bring.create_category(db, group, project, entered)
            return shifts.create_area(db, group, project, shifts.AreaValues(f"Bar {number}"))

        return write

    _first, second = race(factory, add(1), add(2))

    assert isinstance(second, PlanningError), second
    assert second.api_code == "limit_reached"


@pytest.mark.parametrize("what", ["members", "register", "requests"])
def test_people_added_twice_are_there_once(factory: sessionmaker, what: str) -> None:
    """Two organisers add the same people at once; those already there are skipped (#1057)."""
    with factory() as db:
        group, user = make_club(db, "organisation", "mitglieder")
        project = make_project(db, group, "Sommerfest", event_starts_on=FEST)
        member = RegisterPerson(
            account_id=group.account_id, member_number="1", first_name="Hanna", last_name="Muster"
        )
        helper = create_person(db, group, PersonValues("Muster", "Bernd"))
        db.add(member)
        db.commit()
        group_id, project_id = group.id, project.id
        member_id, helper_id = member.id, helper.id
        membership_id = db.scalar(select(Membership.id).where(Membership.user_id == user.id))

    def add(db: Session) -> int:
        """Adds the person.

        :param db: Session of the request.
        :return: How many were added.
        """
        group = db.get_one(Group, group_id)
        if what == "members":
            return len(add_members(db, group, [membership_id], None))
        if what == "register":
            return len(add_register_people(db, group, [member_id], None))
        return len(add_requests(db, group, db.get_one(PlanningProject, project_id), [helper_id]))

    assert race(factory, add, add) == (1, 0)
    with factory() as db:
        counted = PlanningRequest if what == "requests" else PlanningPerson
        assert db.scalar(select(func.count(counted.id))) == (1 if what == "requests" else 2)


def test_two_people_build_no_circle(factory: sessionmaker) -> None:
    """A waits for B and B for A, saved at once: the second one is refused (#1057)."""
    with factory() as db:
        group, _user = make_club(db, "organisation")
        project = make_project(db, group, "Sommerfest", event_starts_on=FEST)
        ids = [make_task(db, project, name).id for name in ("Zelt", "Bühne")]
        db.commit()
        project_id = project.id

    def wait(item: uuid.UUID, other: uuid.UUID) -> Callable[[Session], Any]:
        """Builds the request that lets a task wait for another one.

        :param item: The task that waits.
        :param other: The task it waits for.
        :return: The request.
        """
        refs = [DependencyRef(DependencyKind.TASK, other)]
        return lambda db: set_dependencies(db, db.get_one(PlanningTask, item), refs)

    _first, second = race(factory, wait(ids[0], ids[1]), wait(ids[1], ids[0]))

    assert isinstance(second, PlanningError), second
    with factory() as db:
        assert len(project_dependencies(db, project_id)) == 1


@pytest.mark.parametrize("what", ["shift", "place"])
def test_a_shift_deleted_meanwhile_is_gone(factory: sessionmaker, what: str) -> None:
    """One planner deletes the shift or frees the place while the other one changes it (#1057)."""
    with factory() as db:
        group, _user = make_club(db, "organisation")
        project = make_project(db, group, "Sommerfest", event_starts_on=FEST)
        day = shifts.create_day(db, group, project, shifts.DayValues(FEST))
        area = shifts.create_area(db, group, project, shifts.AreaValues("Kasse"))
        shift = shifts.create_shift(
            db, group, project, shifts.ShiftValues(area.id, day.id, time(18), time(22))
        )
        place = shifts.add_assignment(
            db, group, shift, shifts.AssignmentValues(None, "Nachbarverein")
        )
        db.commit()
        group_id, shift_id, place_id = group.id, shift.id, place.id

    def remove(db: Session) -> None:
        """Deletes the shift, or only the place.

        :param db: Session of the request.
        """
        if what == "shift":
            shifts.delete_shift(db, db.get_one(PlanningShift, shift_id))
        else:
            shifts.remove_assignment(db, db.get_one(PlanningShiftAssignment, place_id))

    def change(db: Session) -> None:
        """Changes the number of places, loaded before the other one is through.

        :param db: Session of the request.
        """
        shifts.update_assignment(
            db,
            db.get_one(Group, group_id),
            db.get_one(PlanningShiftAssignment, place_id),
            shifts.AssignmentValues(None, "Nachbarverein", 2),
        )

    _first, second = race(factory, remove, change)

    assert isinstance(second, LookupError), second


@pytest.mark.parametrize("earlier", ["note", "deleted request", "person"])
def test_nothing_of_a_deleted_person_stays(factory: sessionmaker, earlier: str) -> None:
    """A helper is deleted while somebody writes a note about them or deletes the request (#1057).

    The note goes with the person, whichever of the two is a moment earlier, and a request that
    is gone already does not keep the person.
    """
    with factory() as db:
        group, _user = make_club(db, "organisation")
        project = make_project(db, group, "Sommerfest", event_starts_on=FEST)
        helper = create_person(db, group, PersonValues("Muster", "Hanna"))
        request = add_requests(db, group, project, [helper.id])[0]
        db.commit()
        group_id, helper_id, request_id = group.id, helper.id, request.id

    def write(db: Session) -> None:
        """Writes a note about the person.

        :param db: Session of the request.
        """
        request = db.get_one(PlanningRequest, request_id)
        values = RequestValues(note="Erst nach der Operation")
        update_request(db, db.get_one(Group, group_id), request, values)

    def drop(db: Session) -> None:
        """Takes the person off the list.

        :param db: Session of the request.
        """
        delete_request(db, db.get_one(PlanningRequest, request_id))

    def remove(db: Session) -> int:
        """Deletes the person, whose request the session read before.

        :param db: Session of the request.
        :return: How many requests lost their person.
        """
        assert db.get_one(PlanningRequest, request_id).note is None
        return delete_person(db, db.get_one(PlanningPerson, helper_id))

    if earlier == "person":
        _first, second = race(factory, remove, write)
        assert isinstance(second, PlanningError), second
    else:
        first = write if earlier == "note" else drop
        _first, second = race(factory, first, remove)
        assert second == (1 if earlier == "note" else 0)

    with factory() as db:
        assert db.get(PlanningPerson, helper_id) is None
        request = db.get(PlanningRequest, request_id)
        assert (request is None) == (earlier == "deleted request")
        assert request is None or (request.person_id, request.note) == (None, None)


def test_moving_a_group_waits_for_a_changed_helper(factory: sessionmaker) -> None:
    """A group gets another account while one of its helpers is changed; both count (#1057)."""
    with factory() as db:
        group, user = make_club(db, "organisation", "mitglieder")
        # The card index stays with the club, so another group has to stay there too (#1100)
        make_group(db, "stadt", "Stadtkapelle Beispielstadt", account=group.account)
        member = RegisterPerson(
            account_id=group.account_id, member_number="1", first_name="Hanna", last_name="Muster"
        )
        helper = create_person(db, group, PersonValues("Muster", "Hanna"))
        db.add(member)
        db.flush()
        link(db, group, helper, member.id)
        target = create_account(db, "Neuer Verein", [user])
        db.commit()
        group_id, helper_id, target_id = group.id, helper.id, target.id

    def move(db: Session) -> None:
        """Moves the group.

        :param db: Session of the request.
        """
        move_group(db, db.get_one(Group, group_id), db.get_one(Account, target_id))

    def change(db: Session) -> None:
        """Changes the helper.

        :param db: Session of the request.
        """
        helper = db.get_one(PlanningPerson, helper_id)
        update_person(db, db.get_one(Group, group_id), helper, PersonValues("Muster", "Johanna"))

    _first, second = race(factory, lambda db: lock_groups(db, [group_id]), move, then=change)

    assert second is None
    with factory() as db:
        helper = db.get_one(PlanningPerson, helper_id)
        assert (helper.first_name, helper.register_person_id) == ("Johanna", None)
        assert db.get_one(Group, group_id).account_id == target_id


def test_a_new_name_takes_the_groups_in_order(factory: sessionmaker) -> None:
    """A member of two groups gets a new name while somebody else needs both groups (#1057).

    The shift plans of both show the name. Whoever locks several groups takes them by id, not in
    the order of the people of their card indexes.
    """
    with factory() as db:
        group, user = make_club(db, "organisation")
        other = make_group(db, "zweite", "Zweite Kapelle")
        add_member(db, other, user, Role.EDITOR)
        lower, upper = sorted([group, other], key=lambda each: each.id)
        # The person with the lower id belongs to the group with the higher one
        for number, each in enumerate([upper, lower], start=1):
            membership = db.scalar(select(Membership.id).filter_by(group_id=each.id))
            person = PlanningPerson(
                id=uuid.UUID(int=number),
                group_id=each.id,
                last_name="Beispiel",
                membership_id=membership,
            )
            db.add(person)
            db.flush()
            project = make_project(db, each, "Sommerfest", event_starts_on=FEST)
            day = shifts.create_day(db, each, project, shifts.DayValues(FEST))
            duty = shifts.RoleValues(day.id, ShiftRoleKind.FIRST, person_id=person.id)
            shifts.create_role(db, each, project, duty)
        db.commit()
        lower_id, upper_id, user_id = lower.id, upper.id, user.id

    def rename(db: Session) -> None:
        """Takes over the new name of a login.

        :param db: Session of the request.
        """
        db.get_one(User, user_id).display_name = "Iris Neu"
        db.flush()

    _first, second = race(
        factory,
        lambda db: lock_groups(db, [lower_id]),
        rename,
        then=lambda db: lock_groups(db, [upper_id]),
    )

    assert second is None


@pytest.mark.parametrize("what", ["category", "pledge", "count", "receipt", "member"])
def test_what_is_gone_after_the_wait_is_told(
    factory: sessionmaker, settings: Settings, what: str
) -> None:
    """Whoever waits for a row that is deleted then gets the error that means 404 (#1181)."""
    with factory() as db:
        group, user = make_club(db, "organisation", "inventar", "mitglieder")
        project = make_project(db, group, "Sommerfest", event_starts_on=FEST)
        day = shifts.create_day(db, group, project, shifts.DayValues(FEST))
        cakes = bring.create_category(db, group, project, bring.CategoryValues(day.id, "Kuchen"))
        pledge = bring.add_pledge(db, group, cakes, bring.PledgeValues(name="Hanna"))
        make_inventory_item(db, group)
        member = RegisterPerson(
            account_id=group.account_id, member_number="1", first_name="Hanna", last_name="Muster"
        )
        db.add(member)
        db.flush()
        rows = {
            "category": cakes,
            "pledge": pledge,
            "count": counts.start_count(db, group, user.id, None, None),
            "receipt": make_score_set(db, group),
            "member": member,
        }
        db.commit()
        table, row_id = type(rows[what]), rows[what].id
        group_id, user_id, cakes_id = group.id, user.id, cakes.id

    def remove(db: Session) -> None:
        """Deletes the row.

        :param db: Session of the request.
        """
        db.delete(db.get_one(table, row_id))

    def use(db: Session) -> None:
        """Changes the row, or numbers its slips.

        :param db: Session of the request.
        """
        row = db.get_one(table, row_id)
        if isinstance(row, PlanningBringCategory):
            bring_slips.take_blank_numbers(db, row, 1)
        elif isinstance(row, PlanningBringPledge):
            bring_slips.assign_numbers(db, db.get_one(PlanningBringCategory, cakes_id), [row])
        elif isinstance(row, InventoryCount):
            counts.finish_count(db, row, user_id)
        elif isinstance(row, ScoreSet):
            account_id = db.get_one(Group, group_id).account_id
            paper = io.BytesIO(b"%PDF-1.4\n%%EOF\n")
            replace_receipt(db, settings, account_id, row, paper, "beleg.pdf")
        else:
            user = db.get_one(User, user_id)
            attach_user(db, row, user, Actor.of(user), db.get_one(Group, group_id), settings)

    _first, second = race(factory, remove, use)

    # The scores name it themselves, their pages and the API turn it into 404 as well (#1085)
    error = ScoreSetGoneError if what == "receipt" else ObjectDeletedError
    assert isinstance(second, error), second


def test_two_owners_cannot_demote_each_other(factory: sessionmaker) -> None:
    """Each takes the rights of the other at once; one of them keeps the group."""
    with factory() as db:
        group, iris = make_club(db)
        jo = make_user(db, "Jo Beispiel")
        add_member(db, group, jo, Role.EDITOR)
        group_id, member_role = group.id, standard_role(db, group.id, Role.MEMBER).id
        owners = (iris.id, jo.id)

    def demote(user_id: uuid.UUID, by: uuid.UUID) -> Callable[[Session], None]:
        """Builds the request that leaves somebody the role of a member.

        :param user_id: Who loses their rights.
        :param by: Who does it.
        :return: The request.
        """

        def run(db: Session) -> None:
            """Sets the role.

            :param db: Session of the request.
            """
            membership = db.scalars(
                select(Membership).where(
                    Membership.group_id == group_id, Membership.user_id == user_id
                )
            ).one()
            actor = Actor.of(db.get_one(User, by))
            set_member_roles(db, db.get_one(Group, group_id), membership, [member_role], actor)

        return run

    _first, second = race(factory, demote(owners[0], owners[1]), demote(owners[1], owners[0]))

    assert isinstance(second, RoleError) and second.problem == RoleProblem.LAST_OWNER


# --- Direct debits ------------------------------------------------------------------------------


def close_request(
    settings: Settings, user_id: uuid.UUID, run_id: uuid.UUID, fingerprint: str
) -> Callable[[Session], str]:
    """Builds the request that closes a fee run.

    :param settings: Settings of the app.
    :param user_id: Who closes it.
    :param run_id: The run.
    :param fingerprint: The preview this person saw.
    :return: The request, it answers the reference of the file.
    """

    def run(db: Session) -> str:
        """Closes the run.

        :param db: Session of the request.
        :return: The reference of the file.
        """
        ctx = context(db, user_id)
        return fee_runs.close_run(db, settings, ctx, run_id, fingerprint).reference

    return run


@pytest.mark.parametrize("drafts", [1, 2])
def test_nobody_is_debited_twice(
    factory: sessionmaker, settings: Settings, monkeypatch: pytest.MonkeyPatch, drafts: int
) -> None:
    """The same draft, or two drafts of the same months, closed at once: one file, one debit."""
    stop_clock(monkeypatch)
    with factory() as db:
        club = make_fee_club(db, settings, SLUG)
        kind = club.kind()
        club.payer("Anna", kind)
        runs = [club.draft(kind) for _ in range(drafts)]
        requests = [
            close_request(
                settings, club.ctx.user.id, run.id, fee_preview.build(db, settings, run).fingerprint
            )
            for run in runs
        ]
        db.commit()

    first, second = race(factory, requests[0], requests[-1])

    assert first and isinstance(second, RegisterFeeError) and second.status == 409
    with factory() as db:
        assert db.scalar(select(func.count(RegisterFeeDebit.id))) == 1
        assert db.scalar(select(func.count(RegisterFeeCharge.id))) == 1
        closed = select(func.count(RegisterFeeRun.id)).where(
            RegisterFeeRun.status == FeeRunStatus.CLOSED
        )
        assert db.scalar(closed) == 1


def cancel_request(user_id: uuid.UUID, run_id: uuid.UUID) -> Callable[[Session], FeeRunStatus]:
    """Builds the request that takes a fee run back.

    :param user_id: Who does it.
    :param run_id: The run.
    :return: The request, it answers the status of the run.
    """

    def run(db: Session) -> FeeRunStatus:
        """Takes the run back.

        :param db: Session of the request.
        :return: Its status.
        """
        return fee_runs.cancel_run(db, context(db, user_id), run_id).status

    return run


@pytest.mark.parametrize("returned_first", [True, False])
def test_a_run_is_not_taken_back_while_a_debit_comes_back(
    factory: sessionmaker,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
    returned_first: bool,
) -> None:
    """Whoever is second is told: the bank carried the file out, or there is no debit any more."""
    stop_clock(monkeypatch)
    with factory() as db:
        club = make_fee_club(db, settings, SLUG)
        kind = club.kind()
        club.payer("Anna", kind)
        run_id = club.closed(kind).id
        debit_id = db.scalars(select(RegisterFeeDebit.id)).one()
        user_id = club.ctx.user.id
        db.commit()

    def give_back(db: Session) -> uuid.UUID:
        """Writes down that the debit came back.

        :param db: Session of the request.
        :return: Id of the debit.
        """
        run, form = (
            db.get_one(RegisterFeeRun, run_id),
            fee_charges.ReturnedDebit(FEE_DAY, confirm_refused=True),
        )
        return fee_charges.return_debit(db, context(db, user_id), run, debit_id, form).id

    cancel = cancel_request(user_id, run_id)
    first, second = race(factory, *((give_back, cancel) if returned_first else (cancel, give_back)))

    assert first == (debit_id if returned_first else FeeRunStatus.CANCELLED)
    assert isinstance(second, RegisterFeeError) and second.api_code == "already_done"
    with factory() as db:
        returned = db.get_one(RegisterFeeDebit, debit_id).returned_on
        assert (returned is not None) == returned_first
        assert db.scalar(select(func.count(RegisterFeeCharge.id))) == int(returned_first)


def fee_books(db: Session, settings: Settings) -> tuple[Books, uuid.UUID, uuid.UUID]:
    """Creates a club that keeps books and has a closed fee run in its second group.

    :param db: Database session, committed.
    :param settings: Settings of the app.
    :return: The books, who made the run and the run.
    """
    books = make_books(db, settings, "verein")
    club = make_fee_club(db, settings, SLUG, books.group.account)
    kind = club.kind()
    club.payer("Anna", kind)
    run = club.closed(kind, due_to=date(2026, 4, 30), collect_on=date(2026, 5, 20))
    db.commit()
    return books, club.ctx.user.id, run.id


def test_a_run_booked_meanwhile_is_not_taken_back(
    factory: sessionmaker, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The treasurer books the money while a colleague takes the run back; the money did come."""
    stop_clock(monkeypatch, date(2026, 5, 11))
    with factory() as db:
        books, user_id, run_id = fee_books(db, settings)
        line = books.line("40000", "30.00")
        entry_id = books.booked("30.00", line, direction=EntryDirection.IN).id
        db.commit()
        proposal_id = db.scalars(select(AccountingProposal.id)).one()
        leader_id = books.group.id

    def book(db: Session) -> ProposalStatus:
        """Books the proposal of the run.

        :param db: Session of the request.
        :return: Its status.
        """
        entry = db.get_one(AccountingEntry, entry_id)
        return link_proposal(db, db.get_one(Group, leader_id), proposal_id, entry).status

    first, second = race(factory, book, cancel_request(user_id, run_id))

    assert first == ProposalStatus.ACCEPTED
    assert isinstance(second, RegisterFeeError) and second.api_code == "already_done"
    with factory() as db:
        assert db.get_one(RegisterFeeRun, run_id).status == FeeRunStatus.CLOSED


@pytest.mark.parametrize("closing", [True, False])
def test_a_group_moves_while_its_run_is_closed_or_taken_back(
    factory: sessionmaker, settings: Settings, monkeypatch: pytest.MonkeyPatch, closing: bool
) -> None:
    """The move waits for the run before it holds the books that closing needs last (#720)."""
    stop_clock(monkeypatch, date(2026, 5, 11))
    with factory() as db:
        books, user_id, run_id = fee_books(db, settings)
        cancel_run = cancel_request(user_id, run_id)
        cancel_run(db)
        db.commit()
        club_id, leader_id = books.group.account_id, books.group.id
        kind = db.scalars(select(RegisterFeeKind)).one()
        ctx = context(db, user_id)
        fields = fee_runs.RunFields(
            "Beiträge", None, date(2026, 4, 30), date(2026, 5, 20), [kind.id]
        )
        run = fee_runs.create_run(db, ctx, fields)
        seen = fee_preview.build(db, settings, run).fingerprint
        request = close_request(settings, user_id, run.id, seen)
        if not closing:
            request(db)
            request = cancel_request(user_id, run.id)
        target = create_account(db, "Neuer Verein", [db.get_one(User, user_id)])
        db.commit()
        run_id, group_id, target_id = run.id, ctx.group.id, target.id

    def move(db: Session) -> None:
        """Moves the group.

        :param db: Session of the request.
        """
        move_group(db, db.get_one(Group, group_id), db.get_one(Account, target_id))

    _first, second = race(
        factory, lambda db: fee_runs.find_run(db, club_id, run_id, lock=True), move, then=request
    )

    assert second is None
    with factory() as db:
        run = db.get_one(RegisterFeeRun, run_id)
        assert run.status == (FeeRunStatus.CLOSED if closing else FeeRunStatus.CANCELLED)
        assert (run.account_id, run.group_id) == (club_id, leader_id)


def test_a_charge_paid_meanwhile_is_not_collected(
    factory: sessionmaker, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A payment is written down while a colleague closes the run that would collect it."""
    stop_clock(monkeypatch)
    with factory() as db:
        club = make_fee_club(db, settings, SLUG)
        kind = club.kind()
        anna = club.person("Anna")
        club.assign(anna, kind)
        club.closed(kind)
        charge = db.scalars(select(RegisterFeeCharge)).one()
        club.bank(anna)
        fee_charges.set_to_collect(db, club.ctx.group.account_id, charge.id, True)
        run = club.draft(kind)
        close = close_request(
            settings, club.ctx.user.id, run.id, fee_preview.build(db, settings, run).fingerprint
        )
        db.commit()
        user_id, charge_id = club.ctx.user.id, charge.id

    def pay(db: Session) -> int:
        """Writes the payment down.

        :param db: Session of the request.
        :return: Number of charges paid.
        """
        ctx = context(db, user_id)
        return len(fee_charges.record_payment(db, ctx, [charge_id], paid_on=FEE_DAY))

    first, second = race(factory, pay, close)

    assert first == 1 and isinstance(second, RegisterFeeError) and second.status == 409
    with factory() as db:
        assert db.scalar(select(func.count(RegisterFeeDebit.id))) == 0


def test_a_leaving_reads_the_fees_as_they_are_by_then(
    factory: sessionmaker, settings: Settings
) -> None:
    """The mother stops paying for the child while somebody enters that she leaves."""
    with factory() as db:
        club = make_fee_club(db, settings, SLUG)
        kind = club.kind()
        mother, child = club.person("Petra"), club.person("Lea")
        own = club.assign(mother, kind)
        paid = club.assign(child, kind, payer_person_id=mother.id)
        left = db.scalars(
            select(RegisterValue.id).where(
                RegisterValue.account_id == club.account_id,
                RegisterValue.meaning == StatusMeaning.LEFT,
            )
        ).one()
        user_id, mother_id, own_id, paid_id = club.ctx.user.id, mother.id, own.id, paid.id
        db.commit()

    def stop_paying(db: Session) -> None:
        """Takes the mother off the fee of the child.

        :param db: Session of the request.
        """
        entry = db.get_one(RegisterPersonFee, paid_id)
        owner = db.get_one(RegisterPerson, entry.person_id)
        update_fee(db, context(db, user_id), owner, entry, {"payer_person_id": None})

    def leave(db: Session) -> int:
        """Lets the mother leave.

        :param db: Session of the request.
        :return: Number of fees that ended.
        """
        mother = db.get_one(RegisterPerson, mother_id)
        # Loaded before the wait, as the page does it
        assert db.get_one(RegisterPersonFee, paid_id).payer_person_id == mother_id
        ctx = context(db, user_id)
        return len(add_period(db, ctx, mother, "status", ref_id=left).ended_fees)

    _first, second = race(factory, stop_paying, leave)

    assert second == 1
    with factory() as db:
        assert db.get_one(RegisterPersonFee, paid_id).valid_to is None
        assert db.get_one(RegisterPersonFee, own_id).valid_to is not None


# --- Committee ----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("before", "after", "status"),
    [(None, "Jo Beispiel", MeetingStatus.SIGNING), ("Jo Beispiel", None, MeetingStatus.FINAL)],
)
def test_closing_the_minutes_follows_the_chair_named_a_moment_earlier(
    factory: sessionmaker, before: str | None, after: str | None, status: MeetingStatus
) -> None:
    """Whether the minutes wait for a signature is decided on what they say when they close.

    A chair entered at the same moment has to sign; one taken out leaves no line that nobody can
    sign (#1090).
    """
    with factory() as db:
        group, iris = make_club(db, "ausschuss")
        meeting = make_committee_meeting(db, group)
        meeting.chair_name = before
        start_meeting(db, meeting)
        submit_for_review(db, meeting)
        db.commit()
        group_id, user_id, meeting_id = group.id, iris.id, meeting.id

    def name_the_chair(db: Session) -> None:
        """Enters or takes out the chair.

        :param db: Session of the request.
        """
        meeting = db.get_one(CommitteeMeeting, meeting_id)
        values = MeetingValues(
            day=meeting.day, title=meeting.title, chair=CommitteePerson(name=after)
        )
        update_meeting(db, db.get_one(Group, group_id), meeting, values)

    def close(db: Session) -> MeetingStatus:
        """Closes the minutes.

        :param db: Session of the request.
        :return: The status they have then.
        """
        closed = change_status(
            db,
            db.get_one(Group, group_id),
            db.get_one(CommitteeMeeting, meeting_id),
            MeetingStatus.FINAL,
            db.get_one(User, user_id),
            can_release=True,
        )
        return closed.status

    _first, second = race(factory, name_the_chair, close)

    assert second == status


def test_leaving_and_closing_the_minutes_do_not_lock_each_other_out(factory: sessionmaker) -> None:
    """A member leaves while the minutes that name them as the chair are closed (#1188).

    Who leaves has the group and needs the meeting. Closing it must not hold the meeting while it
    waits for the group.
    """
    with factory() as db:
        group, iris = make_club(db, "ausschuss")
        kim = make_user(db, "Kim Beispiel")
        member = add_member(db, group, kim, Role.MEMBER)
        meeting = make_committee_meeting(db, group)
        meeting.chair_membership_id = member.id
        start_meeting(db, meeting)
        submit_for_review(db, meeting)
        db.commit()
        group_id, user_id, meeting_id, member_id = group.id, iris.id, meeting.id, member.id

    def leave(db: Session) -> None:
        """Lets the chair leave the group.

        :param db: Session of the request.
        """
        leave_group(db, db.get_one(Group, group_id), db.get_one(Membership, member_id))

    def close(db: Session) -> str | None:
        """Closes the minutes.

        :param db: Session of the request.
        :return: The chair they name.
        """
        closed = change_status(
            db,
            db.get_one(Group, group_id),
            db.get_one(CommitteeMeeting, meeting_id),
            MeetingStatus.FINAL,
            db.get_one(User, user_id),
            can_release=True,
        )
        return closed.chair_name

    _first, second = race(
        factory, lambda db: lock_group(db, db.get_one(Group, group_id)), close, then=leave
    )

    assert second == "Kim Beispiel"


def test_ticking_off_and_changing_a_task_both_count(factory: sessionmaker) -> None:
    """A member ticks off their task while the committee gives it a new day (#1188)."""
    with factory() as db:
        group, iris = make_club(db, "ausschuss")
        member = db.scalars(select(Membership).where(Membership.user_id == iris.id)).one()
        meeting = make_committee_meeting(db, group)
        who = AssigneeValues(CommitteePerson(membership_id=member.id))
        task = create_task(db, group, meeting, TaskValues(title="Halle buchen", assignees=(who,)))
        db.commit()
        group_id, user_id, member_id = group.id, iris.id, member.id
        task_id = task.id

    def move(db: Session) -> None:
        """Gives the task a new day.

        :param db: Session of the request.
        """
        values = TaskValues(title="Halle buchen", due_on=TODAY, assignees=(who,))
        update_task(db, db.get_one(Group, group_id), db.get_one(CommitteeTask, task_id), values)

    def tick_off(db: Session) -> CommitteeTaskStatus:
        """Ticks the task off.

        :param db: Session of the request.
        :return: Its status then.
        """
        member = db.get_one(Membership, member_id)
        done = CommitteeTaskStatus.DONE
        user = db.get_one(User, user_id)
        return update_own_task(
            db, member, task_id, user, status=done, note="Zugesagt", note_given=True
        ).status

    _first, second = race(factory, lambda db: lock_groups(db, [group_id]), tick_off, then=move)

    assert second == CommitteeTaskStatus.DONE
    with factory() as db:
        task = db.get_one(CommitteeTask, task_id)
        assert (task.status, task.due_on, task.note) == (
            CommitteeTaskStatus.DONE,
            TODAY,
            "Zugesagt",
        )


@pytest.mark.parametrize("confidential", [False, True])
def test_changing_a_topic_and_taking_it_into_a_meeting_both_count(
    factory: sessionmaker, confidential: bool
) -> None:
    """A topic gets a new title while it is put on an agenda (#1188).

    A change of the flag locks the topic before it writes it, so it has a way of its own.
    """
    with factory() as db:
        group, _iris = make_club(db, "ausschuss")
        meeting = make_committee_meeting(db, group)
        topic = create_topic(db, group, TopicValues(title="Probenraum"))
        db.commit()
        group_id, meeting_id, topic_id = group.id, meeting.id, topic.id

    def take(db: Session) -> None:
        """Puts the topic on the agenda.

        :param db: Session of the request.
        """
        meeting = db.get_one(CommitteeMeeting, meeting_id)
        group = db.get_one(Group, group_id)
        take_into_meeting(db, group, meeting, [topic_id], can_confidential=True)

    def rename(db: Session) -> str:
        """Changes the topic.

        :param db: Session of the request.
        :return: Its title then.
        """
        topic = db.get_one(CommitteeTopic, topic_id)
        values = TopicValues(title="Neuer Probenraum", confidential=confidential)
        return update_topic(db, db.get_one(Group, group_id), topic, values).title

    _first, second = race(factory, lambda db: lock_groups(db, [group_id]), rename, then=take)

    assert second == "Neuer Probenraum"
    with factory() as db:
        topic = db.get_one(CommitteeTopic, topic_id)
        assert (topic.title, topic.status) == ("Neuer Probenraum", TopicStatus.SCHEDULED)
        assert topic.confidential is confidential


def test_renaming_a_regulation_and_starting_a_draft_both_count(factory: sessionmaker) -> None:
    """The statute gets a new title while somebody starts its next version (#1188)."""
    with factory() as db:
        group, _iris = make_club(db, "ausschuss")
        bylaw = create_bylaw(db, group, BylawKind.STATUTE, "Satzung")
        db.commit()
        group_id, bylaw_id = group.id, bylaw.id

    def rename(db: Session) -> None:
        """Changes the title.

        :param db: Session of the request.
        """
        update_bylaw(db, db.get_one(CommitteeBylaw, bylaw_id), title="Vereinssatzung")

    def draft(db: Session) -> BylawStatus:
        """Starts a version.

        :param db: Session of the request.
        :return: Its status.
        """
        return create_version(db, db.get_one(CommitteeBylaw, bylaw_id), None).status

    _first, second = race(factory, lambda db: lock_groups(db, [group_id]), draft, then=rename)

    assert second == BylawStatus.DRAFT
    with factory() as db:
        assert db.get_one(CommitteeBylaw, bylaw_id).title == "Vereinssatzung"


def test_a_new_default_waits_for_changes_of_the_old_one(factory: sessionmaker) -> None:
    """A template becomes the default while somebody renames the one that was it (#1188)."""
    with factory() as db:
        group, _iris = make_club(db, "ausschuss")
        old = create_template(db, group, TemplateValues(name="Sitzung", is_default=True))
        new = create_template(db, group, TemplateValues(name="Sondersitzung"))
        db.commit()
        group_id, old_id, new_id = group.id, old.id, new.id

    def rename(db: Session) -> None:
        """Changes the default template.

        :param db: Session of the request.
        """
        values = TemplateValues(name="Ausschusssitzung", is_default=True)
        group = db.get_one(Group, group_id)
        update_template(db, group, db.get_one(CommitteeTemplate, old_id), values)

    def make_default(db: Session) -> bool:
        """Makes the other template the default.

        :param db: Session of the request.
        :return: Whether it is.
        """
        values = TemplateValues(name="Sondersitzung", is_default=True)
        group = db.get_one(Group, group_id)
        template = db.get_one(CommitteeTemplate, new_id)
        return update_template(db, group, template, values).is_default

    _first, second = race(
        factory, lambda db: lock_groups(db, [group_id]), make_default, then=rename
    )

    assert second is True
    with factory() as db:
        old = db.get_one(CommitteeTemplate, old_id)
        assert (old.name, old.is_default) == ("Ausschusssitzung", False)


def test_a_task_is_handed_over_while_it_gets_a_new_day(factory: sessionmaker) -> None:
    """The project gets the task as it is after the change that was a moment earlier (#1188)."""
    with factory() as db:
        group, iris = make_club(db, "ausschuss", "organisation")
        project = make_project(db, group, "Sommerfest")
        meeting = make_committee_meeting(db, group)
        task = create_task(db, group, meeting, TaskValues(title="Halle buchen"))
        db.commit()
        group_id, user_id, project_id = group.id, iris.id, project.id
        task_id = task.id

    def move(db: Session) -> None:
        """Gives the task a new day.

        :param db: Session of the request.
        """
        values = TaskValues(title="Halle buchen", due_on=TODAY)
        update_task(db, db.get_one(Group, group_id), db.get_one(CommitteeTask, task_id), values)

    def give_away(db: Session) -> uuid.UUID:
        """Hands the task over to the project.

        :param db: Session of the request.
        :return: The new task of the project.
        """
        task = db.get_one(CommitteeTask, task_id)
        return hand_over(db, context(db, user_id), task, project_id).id

    _first, second = race(factory, lambda db: lock_groups(db, [group_id]), give_away, then=move)

    assert isinstance(second, uuid.UUID), second
    with factory() as db:
        assert db.get_one(PlanningTask, second).due_on == TODAY


@pytest.mark.parametrize("meanwhile", ["handed over", "dropped", "deleted"])
@pytest.mark.parametrize("own", [True, False], ids=["member", "committee"])
def test_a_task_is_ticked_as_it_is_by_then(
    factory: sessionmaker, meanwhile: str, own: bool
) -> None:
    """What happened to a task a moment earlier counts, for the member and the committee (#1188).

    The answer is the one of two requests after each other: a task that was handed over is not
    taken up again, a member does not touch a dropped one, a deleted one is not found.
    """
    with factory() as db:
        group, iris = make_club(db, "ausschuss", "organisation")
        member = db.scalars(select(Membership).where(Membership.user_id == iris.id)).one()
        project = make_project(db, group, "Sommerfest")
        meeting = make_committee_meeting(db, group)
        who = AssigneeValues(CommitteePerson(membership_id=member.id))
        task = create_task(db, group, meeting, TaskValues(title="Halle buchen", assignees=(who,)))
        db.commit()
        user_id, member_id = iris.id, member.id
        project_id, task_id = project.id, task.id

    def before(db: Session) -> None:
        """Does what comes a moment earlier.

        :param db: Session of the request.
        """
        task = db.get_one(CommitteeTask, task_id)
        if meanwhile == "handed over":
            hand_over(db, context(db, user_id), task, project_id)
        elif meanwhile == "dropped":
            set_task_status(db, task, CommitteeTaskStatus.DROPPED, db.get_one(User, user_id))
        else:
            delete_task(db, task)

    def take_up(db: Session) -> CommitteeTaskStatus:
        """Says that the work on the task has begun.

        :param db: Session of the request.
        :return: Its status then.
        """
        task = db.get_one(CommitteeTask, task_id)
        user, status = db.get_one(User, user_id), CommitteeTaskStatus.IN_PROGRESS
        if own:
            member = db.get_one(Membership, member_id)
            return update_own_task(db, member, task_id, user, status=status).status
        return set_task_status(db, task, status, user).status

    _first, second = race(factory, before, take_up)

    if meanwhile == "deleted":
        assert isinstance(second, LookupError), second
    elif meanwhile == "handed over" or own:
        assert isinstance(second, CommitteeError) and second.api_code == "closed", second
    else:
        # The committee may take up a task it dropped; the history names both steps
        assert second == CommitteeTaskStatus.IN_PROGRESS
        with factory() as db:
            steps = db.scalars(
                select(ObjectEvent.data["status"]).where(
                    ObjectEvent.object_id == task_id, ObjectEvent.event == "status"
                )
            ).all()
        assert sorted(steps) == [["dropped", "in_progress"], ["open", "dropped"]]


def test_a_note_of_a_task_deleted_a_moment_earlier_is_refused(factory: sessionmaker) -> None:
    """Nothing is written to a task that is gone (#1188)."""
    with factory() as db:
        group, _iris = make_club(db, "ausschuss")
        meeting = make_committee_meeting(db, group)
        task = create_task(db, group, meeting, TaskValues(title="Halle buchen"))
        db.commit()
        task_id = task.id

    _first, second = race(
        factory,
        lambda db: delete_task(db, db.get_one(CommitteeTask, task_id)),
        lambda db: set_task_note(db, db.get_one(CommitteeTask, task_id), "Zugesagt"),
    )

    assert isinstance(second, LookupError), second


@pytest.mark.parametrize("meanwhile", ["taken into a meeting", "deleted"])
@pytest.mark.parametrize("wanted", ["done", "delete"])
def test_a_topic_is_settled_as_it_is_by_then(
    factory: sessionmaker, meanwhile: str, wanted: str
) -> None:
    """A topic somebody just put on an agenda is not ticked off by hand (#1188)."""
    with factory() as db:
        group, _iris = make_club(db, "ausschuss")
        meeting = make_committee_meeting(db, group)
        topic = create_topic(db, group, TopicValues(title="Probenraum"))
        db.commit()
        group_id, meeting_id, topic_id = group.id, meeting.id, topic.id

    def before(db: Session) -> None:
        """Does what comes a moment earlier.

        :param db: Session of the request.
        """
        if meanwhile == "deleted":
            delete_topic(db, db.get_one(CommitteeTopic, topic_id))
            return
        meeting = db.get_one(CommitteeMeeting, meeting_id)
        group = db.get_one(Group, group_id)
        take_into_meeting(db, group, meeting, [topic_id], can_confidential=True)

    def settle(db: Session) -> None:
        """Ticks the topic off or deletes it.

        :param db: Session of the request.
        """
        topic = db.get_one(CommitteeTopic, topic_id)
        if wanted == "delete":
            delete_topic(db, topic)
        else:
            set_topic_status(db, topic, TopicStatus.DONE)

    _first, second = race(factory, before, settle)

    if meanwhile == "deleted":
        assert isinstance(second, LookupError), second
    elif wanted == "done":
        assert isinstance(second, CommitteeError) and second.api_code == "conflict", second
    else:
        assert second is None


def test_a_change_of_the_statute_rejected_a_moment_earlier_is_not_adopted(
    factory: sessionmaker,
) -> None:
    """The result of the vote counts as it is once the statute is changed (#1188)."""
    with factory() as db:
        group, _iris = make_club(db, "ausschuss")
        bylaw = create_bylaw(db, group, BylawKind.STATUTE, "Satzung")
        draft = create_version(db, bylaw, None)
        paragraph = ParagraphInput("Der Verein heißt Stadtkapelle Beispielstadt.", "1")
        replace_outline(db, draft, [SectionInput("1", "Name", [paragraph])])
        meeting = make_committee_meeting(db, group)
        change = DecisionValues(
            text="Satzung neu",
            majority=Majority.TWO_THIRDS,
            assembly=DecisionAssembly(DecisionKind.BYLAW_CHANGE, None, draft.id, False),
        )
        decision = create_decision(db, group, meeting, change)
        start_meeting(db, meeting)
        db.commit()
        group_id, draft_id, decision_id = group.id, draft.id, decision.id

    def reject(db: Session) -> None:
        """Corrects the result.

        :param db: Session of the request.
        """
        rejected = replace(change, result=DecisionResult.REJECTED)
        update_decision(db, db.get_one(CommitteeDecision, decision_id), rejected)

    def adopt(db: Session) -> None:
        """Adopts the draft.

        :param db: Session of the request.
        """
        decision = db.get_one(CommitteeDecision, decision_id)
        adopt_bylaw_change(db, db.get_one(Group, group_id), decision)

    _first, second = race(factory, reject, adopt)

    assert isinstance(second, CommitteeError) and second.api_code == "conflict", second
    with factory() as db:
        assert db.get_one(CommitteeBylawVersion, draft_id).status == BylawStatus.DRAFT


# --- The committee: gone, called off or confidential a moment earlier (#1200) --------------------

COMMITTEE_PAGE = f"/g/{SLUG}/committee"
COMMITTEE_API = f"/api/v1/g/{SLUG}/committee"


@pytest.fixture
def send(app: FastAPI, factory: sessionmaker, settings: Settings) -> Callable[..., Request]:
    """Sends requests of a member to the app, each with a session that really commits.

    :param app: App under test.
    :param factory: Sessions of the own database.
    :param settings: Settings of the app.
    :return: Function that builds the request for ``race`` from the way (``web`` or ``api``), the
        method, the path below the committee and the form or JSON body.
    """

    def own_session() -> Iterator[Session]:
        """Opens a session per request, as in production.

        :return: Iterator yielding the session.
        """
        with factory() as db:
            yield db

    app.dependency_overrides[get_db] = own_session
    idp = FakeIdp()
    use_fake_idp(app, settings, idp)

    def build(way: str, method: str, path: str, body: dict[str, Any] | None = None) -> Request:
        """Builds one request.

        :param way: ``web`` or ``api``.
        :param method: HTTP method.
        :param path: Path below the committee.
        :param body: Form or JSON.
        :return: The request, its answer is the status code.
        """

        def request(_db: Session) -> int:
            """Sends it; the session of ``race`` stays unused.

            :param _db: Session of ``race``.
            :return: Status code.
            """
            client = TestClient(app, follow_redirects=False)
            if way == "api":
                answer = client.request(
                    method, COMMITTEE_API + path, json=body, headers=bearer(idp.token())
                )
            else:
                with factory() as db:
                    user = db.scalars(select(User).filter_by(oidc_subject=API_SUBJECT)).one()
                log_in(client, user, settings)
                answer = client.request(method, COMMITTEE_PAGE + path, data=body or {})
            return answer.status_code

        return request

    return build


def make_writer(db: Session, group: Group, *rights: str) -> None:
    """Adds the member behind the requests of ``send``, with one role of its own.

    :param db: Database session, committed.
    :param group: The group.
    :param rights: Rights of the module, e.g. ``schreiben``.
    """
    member = api_member(db, group)
    role = GroupRole(group_id=group.id, name="Schriftführung")
    role.permissions = [RolePermission(permission=f"ausschuss.{right}") for right in rights]
    db.add(role)
    member.roles = [role]
    db.commit()


# What somebody without the right for confidential items sends, per object and way: method, path
# and body of a change, the last one deletes the object. ``{id}`` is the object, ``{item}`` the
# agenda item it belongs to, ``{version}`` the version of that item, ``{meeting}`` the meeting
SECRET_CASES = {
    ("topic", "web"): [
        ("POST", "/topics/{id}", {"title": "Neu"}),
        ("POST", "/topics/{id}/status", {"status": "done"}),
        ("POST", "/topics/{id}/responsibles", {}),
        ("POST", "/topics/{id}/delete", {}),
    ],
    ("topic", "api"): [
        ("PATCH", "/topics/{id}", {"title": "Neu"}),
        ("PATCH", "/topics/{id}", {"responsible_ids": []}),
        ("DELETE", "/topics/{id}", None),
    ],
    ("task", "web"): [
        ("POST", "/tasks/{id}", {"title": "Neu"}),
        ("POST", "/tasks/{id}/status", {"status": "done"}),
        ("POST", "/meetings/{meeting}/tasks", {"title": "Noch eine", "item": "{item}"}),
        ("POST", "/tasks/{id}/delete", {}),
    ],
    ("task", "api"): [
        ("PATCH", "/tasks/{id}", {"title": "Neu"}),
        ("POST", "/tasks", {"title": "Noch eine", "item_id": "{item}"}),
        ("DELETE", "/tasks/{id}", None),
    ],
    ("decision", "web"): [
        ("POST", "/decisions/{id}", {"text": "Neu"}),
        ("POST", "/meetings/{meeting}/decisions", {"text": "Noch einer", "item": "{item}"}),
        ("POST", "/decisions/{id}/delete", {}),
    ],
    ("decision", "api"): [
        ("PATCH", "/decisions/{id}", {"text": "Neu"}),
        ("POST", "/items/{item}/decisions", {"text": "Noch einer"}),
        ("DELETE", "/decisions/{id}", None),
    ],
    ("document", "web"): [
        ("POST", "/meetings/{meeting}/documents", {"url": "https://example.org", "item": "{item}"}),
        ("POST", "/documents/{id}/delete", {}),
    ],
    ("document", "api"): [("DELETE", "/documents/{id}", None)],
    ("item", "web"): [
        ("POST", "/meetings/{meeting}/items/{id}", {"title": "Neu", "version": "{version}"}),
        ("POST", "/meetings/{meeting}/items/{id}/delete", {}),
    ],
    ("item", "api"): [
        ("PATCH", "/items/{id}", {"title": "Neu", "version": "{version}"}),
        ("DELETE", "/items/{id}?version={version}", None),
    ],
}


@pytest.mark.parametrize(("what", "way"), SECRET_CASES)
def test_what_just_became_confidential_is_closed_to_others(
    factory: sessionmaker, send: Callable[..., Request], what: str, way: str
) -> None:
    """Without the right a change gets the 404 it would get a moment later (#1200)."""
    with factory() as db:
        group, _iris = make_club(db, "ausschuss")
        make_writer(db, group, "lesen", "schreiben")
        meeting = make_committee_meeting(db, group)
        item = make_committee_item(db, group, make_committee_section(db, group, meeting))
        objects = {
            "item": item,
            "topic": make_committee_topic(db, group),
            "task": create_task(db, group, meeting, TaskValues(title="Saal", item_id=item.id)),
            "decision": create_decision(
                db, group, meeting, DecisionValues(text="Gekauft", item_id=item.id)
            ),
            "document": add_link(db, meeting, "https://example.org", item=item),
        }
        db.commit()
        row = objects[what]
        table = type(row)
        ids = {"id": str(row.id), "item": str(item.id), "meeting": str(meeting.id)}
        flagged = objects["topic"] if what == "topic" else item
        flagged_table, flagged_id, group_id = type(flagged), flagged.id, group.id

    def flag(confidential: bool) -> Callable[[Session], None]:
        """Builds the change of the flag by somebody else.

        :param confidential: The new flag.
        :return: The request.
        """

        def change(db: Session) -> None:
            """Sets the flag like the services do, with the group locked.

            :param db: Session of the request.
            """
            lock_groups(db, [group_id])
            db.get_one(flagged_table, flagged_id).confidential = confidential

        return change

    def stored(db: Session) -> list[str]:
        """Reads all there is of the kind.

        :param db: Session for looking.
        :return: The rows as text.
        """
        columns = [each for each in table.__table__.c if each.name != "change_seq"]
        found = db.execute(select(*columns).order_by(table.id)).all()
        return [str(each) for each in found]

    for method, path, body in SECRET_CASES[what, way]:
        with factory() as db:
            ids["version"] = str(db.get_one(CommitteeItem, item.id).version)
        filled = body and {
            key: value.format(**ids) if isinstance(value, str) else value
            for key, value in body.items()
        }
        request = send(way, method, path.format(**ids), filled)

        def snapshot(db: Session) -> list[str]:
            """Flags the object and keeps what there is.

            :param db: Session of the request.
            :return: All rows of the kind.
            """
            flag(True)(db)
            db.flush()
            return stored(db)

        before, answer = race(factory, snapshot, request)

        assert answer == 404, f"{method} {path}: {answer}"
        with factory() as db:
            assert stored(db) == before, f"{method} {path}"
            flag(False)(db)
            db.commit()
            # The same request goes through as soon as the object is open again
            assert request(db) < 400, f"{method} {path}"


# What somebody sends for an object that is deleted at the same moment, per object and way
GONE_CASES = {
    ("appointment", "web"): ("POST", "/appointments/{id}/status", {"status": "accepted"}),
    ("appointment", "api"): ("PATCH", "/appointments/{id}", {"status": "accepted"}),
    ("meeting", "web"): ("POST", "/meetings/{meeting}/attendance", {"status": "present"}),
    ("meeting", "api"): ("PUT", "/meetings/{meeting}/attendance/me", {"status": "present"}),
    ("election", "web"): (
        "POST",
        "/meetings/{meeting}/assembly/elections/{id}",
        {"office_name": "Kasse"},
    ),
    ("election", "api"): ("PATCH", "/meetings/{meeting}/elections/{id}", {"accepted": True}),
    ("bylaw", "web"): ("POST", "/bylaws/{bylaw}/versions", {"label": "Neu"}),
    ("bylaw", "api"): ("POST", "/bylaws/{bylaw}/versions", {"label": "Neu"}),
    ("version", "web"): ("POST", "/bylaws/{bylaw}/versions/{id}/label", {"label": "Neu"}),
    ("version", "api"): ("PATCH", "/bylaws/{bylaw}/versions/{id}", {"label": "Neu"}),
}


@pytest.mark.parametrize(("what", "way"), GONE_CASES)
def test_what_was_deleted_a_moment_earlier_is_not_found(
    factory: sessionmaker, send: Callable[..., Request], settings: Settings, what: str, way: str
) -> None:
    """Page and API answer 404 instead of an error (#1200)."""
    with factory() as db:
        group, _iris = make_club(db, "ausschuss")
        make_writer(db, group, "lesen", "schreiben", "vorlagen")
        meeting = make_committee_meeting(db, group)
        meeting.kind = MeetingKind.GENERAL_ASSEMBLY  # Results of elections belong to one
        bylaw = create_bylaw(db, group, BylawKind.STATUTE, "Satzung")
        invitation = AppointmentValues(
            title="Frühschoppen", starts_on=TODAY, origin=AppointmentOrigin.INVITATION
        )
        objects = {
            "appointment": create_appointment(db, group, invitation),
            "meeting": meeting,
            "election": create_election(db, group, meeting, ElectionValues(office_name="Kasse")),
            "bylaw": bylaw,
            "version": create_version(db, bylaw, None),
        }
        db.commit()
        ids = {"id": objects[what].id, "meeting": meeting.id, "bylaw": bylaw.id}
        table = type(objects[what])
    drop = {
        "appointment": delete_appointment,
        "meeting": lambda db, row: delete_meeting(db, row, file_store(settings)),
        "election": delete_election,
        "bylaw": delete_bylaw,
        "version": delete_version,
    }[what]
    method, path, body = GONE_CASES[what, way]

    _first, answer = race(
        factory,
        lambda db: drop(db, db.get_one(table, ids["id"])),
        send(way, method, path.format(**ids), body),
    )

    assert answer == 404, answer


@pytest.mark.parametrize("wanted", ["answer sent", "status"])
def test_an_invitation_called_off_a_moment_earlier_stays_called_off(
    factory: sessionmaker, wanted: str
) -> None:
    """The answer to an invitation is marked by the status it has by then (#1200)."""
    with factory() as db:
        group, _iris = make_club(db, "ausschuss")
        values = AppointmentValues(
            title="Frühschoppen",
            starts_on=TODAY,
            origin=AppointmentOrigin.INVITATION,
            status=AppointmentStatus.ACCEPTED,
        )
        row = create_appointment(db, group, values)
        db.commit()
        group_id, appointment_id = group.id, row.id

    def call_off(db: Session) -> None:
        """Calls it off and moves it.

        :param db: Session of the request.
        """
        group, row = db.get_one(Group, group_id), db.get_one(CommitteeAppointment, appointment_id)
        later = replace(
            values_from(row), status=AppointmentStatus.CANCELLED, title="Frühschoppen (abgesagt)"
        )
        update_appointment(db, group, row, later)

    def answer(db: Session) -> None:
        """Marks the answer as sent, or declines.

        :param db: Session of the request.
        """
        group, row = db.get_one(Group, group_id), db.get_one(CommitteeAppointment, appointment_id)
        if wanted == "status":
            set_appointment_status(db, group, row, AppointmentStatus.DECLINED)
        else:
            set_reply_sent(db, group, row, True)

    _first, second = race(factory, call_off, answer)

    with factory() as db:
        row = db.get_one(CommitteeAppointment, appointment_id)
        assert row.title == "Frühschoppen (abgesagt)"
        if wanted == "status":
            # Declining is a step of its own, on the values as they are by then
            assert second is None and row.status == AppointmentStatus.DECLINED
            steps = db.scalars(
                select(ObjectEvent.data["changes"]["status"]).where(
                    ObjectEvent.object_id == appointment_id, ObjectEvent.event == "status"
                )
            ).all()
            assert steps == [["cancelled", "declined"]]
        else:
            assert isinstance(second, CommitteeError), second
            assert (row.status, row.reply_sent) == (AppointmentStatus.CANCELLED, False)


# --- A group moves to another account while its club works on the card index (#1100) -------------


def moving(club: Club) -> Callable[[Session], None]:
    """Builds the request of the app admin that moves the first group of a club.

    :param club: The club.
    :return: The request.
    """

    def move(db: Session) -> None:
        """Moves the group.

        :param db: Session of the request.
        """
        move_group(db, db.get_one(Group, club.group.id), db.get_one(Account, club.target.id))

    return move


@pytest.mark.parametrize("change", ["name", "areas"])
def test_a_change_during_a_move_stays_in_the_club(factory: sessionmaker, change: str) -> None:
    """The history of a person never ends up in the account the group went to."""
    with factory() as db:
        club = Club(db)
        db.commit()

    def edit(db: Session) -> None:
        """Changes the person from the group that is about to leave.

        :param db: Session of the request.
        """
        user = db.get_one(User, club.owner.id)
        ctx = load_group_context(club.group.slug, user, db)
        person = db.get_one(RegisterPerson, club.person.id)
        if change == "name":
            update_register_person(db, ctx, person, {"last_name": "Beispiel"})
        else:
            other = area_of(db, club.youth)
            add_period(db, ctx, person, "areas", ref_id=other.id, valid_from=today())

    _, answer = race(factory, moving(club), edit)

    assert answer is None
    with factory() as db:
        events = select(ObjectEvent.group_id).where(ObjectEvent.object_id == club.person.id)
        assert set(db.scalars(events)) == {club.youth.id}


def test_a_move_waits_for_the_sync_of_the_memberships(factory: sessionmaker) -> None:
    """The sync locks the account and then the group; the move must not hold the group by then.

    The person is new, so the move sees nothing it could wait for before it takes the group.
    """
    with factory() as db:
        club = Club(db)
        newcomer = make_user(db, "Nora Neu")
        db.commit()
        number = "2"

    def join_club(db: Session) -> None:
        """Adds the person to the card index, which takes a change number of the account.

        :param db: Session of the request.
        """
        user = db.get_one(User, newcomer.id)
        person = make_person(db, db.get_one(Account, club.account.id), number, "Neu", user)
        give_area(db, person, db.get_one(Group, club.group.id), today())

    def sync(db: Session) -> None:
        """Gives the person their membership.

        :param db: Session of the same request.
        """
        person = db.scalars(
            select(RegisterPerson).where(RegisterPerson.member_number == number)
        ).one()
        assert sync_person(db, person).added == 1

    _, answer = race(factory, join_club, moving(club), then=sync)

    assert answer is None
    with factory() as db:
        assert db.get_one(Group, club.group.id).account_id == club.target.id
        assert db.scalar(select(Membership.id).where(Membership.user_id == newcomer.id))


def test_a_nightly_sync_during_a_move_throws_nobody_out(factory: sessionmaker) -> None:
    """It waits, then the group is no longer one of the card index."""
    with factory() as db:
        club = Club(db)
        db.commit()
        before = club.members(club.group)

    _, answer = race(
        factory, moving(club), lambda db: sync_account(db, db.get_one(Account, club.account.id))
    )

    assert not answer.changed
    with factory() as db:
        members = select(func.count()).select_from(Membership)
        assert db.scalar(members.where(Membership.group_id == club.group.id)) == before


@pytest.mark.parametrize("way", ["switch", "lead"])
def test_a_module_is_not_led_by_a_group_that_just_left(
    factory: sessionmaker, settings: Settings, way: str
) -> None:
    """Else the old club would have a leading group in another club and never get the module."""
    with factory() as db:
        club = Club(db)
        db.commit()

    def lead(db: Session) -> None:
        """Switches the books on in the group, from its settings or from the page of the account.

        :param db: Session of the request.
        """
        group = db.get_one(Group, club.group.id)
        if way == "switch":
            switch_modules(db, group, [*group.enabled_modules, "buchhaltung"])
        else:
            account = db.get_one(Account, club.account.id)
            set_leading_group(db, settings, account, "buchhaltung", group)

    _, answer = race(factory, moving(club), lead)

    assert isinstance(answer, GroupMovedError if way == "switch" else LeadingGroupError)
    assert answer.api_code == "conflict"
    with factory() as db:
        assert db.scalar(select(func.count()).select_from(AccountModuleGroup)) == 0
        assert "buchhaltung" not in db.get_one(Group, club.group.id).enabled_modules


def test_a_group_moves_from_where_it_really_is(factory: sessionmaker) -> None:
    """Two moves of a group at once: the second one would leave the data of the new club behind."""
    with factory() as db:
        club = Club(db)
        third = create_account(db, "Dritter Verein", [club.owner])
        db.commit()

    def move_on(db: Session) -> None:
        """Moves the group somewhere else.

        :param db: Session of the request.
        """
        move_group(db, db.get_one(Group, club.group.id), db.get_one(Account, third.id))

    _, answer = race(factory, moving(club), move_on)

    assert isinstance(answer, AccountError)
    assert answer.api_code == "conflict"
    with factory() as db:
        assert db.get_one(Group, club.group.id).account_id == club.target.id


def leaving(club: Club) -> Callable[[Session], None]:
    """Builds the very first step of a move, so another request meets it halfway.

    :param club: The club.
    :return: The step; ``moving`` goes on from there.
    """
    return lambda db: lock_for_move(db, club.account.id)


def test_a_role_goes_while_its_group_moves(factory: sessionmaker) -> None:
    """Deleting the role changes a function of the card index, which the move holds by then."""
    with factory() as db:
        club = Club(db)
        role = create_role(db, club.group, "Notenarchiv", [], Actor.of(club.owner))
        club.function.role_id = role.id
        db.commit()

    def delete(db: Session) -> None:
        """Deletes the role.

        :param db: Session of the request.
        """
        actor = Actor.of(db.get_one(User, club.owner.id))
        delete_role(db, db.get_one(Group, club.group.id), db.get_one(GroupRole, role.id), actor)

    _, answer = race(factory, leaving(club), delete, then=moving(club))

    assert answer is None
    with factory() as db:
        assert db.get(GroupRole, role.id) is None
        assert db.get_one(Group, club.group.id).account_id == club.target.id


def test_an_account_goes_without_the_group_that_leaves_it(
    factory: sessionmaker, settings: Settings
) -> None:
    """The deletion waits for the move before it locks the accounts, which the move needs last."""
    with factory() as db:
        club = Club(db)
        club.account.state = AccountState.DELETION
        name = club.account.name
        db.commit()

    _, answer = race(
        factory,
        leaving(club),
        lambda db: delete_account(db, settings, db.get_one(Account, club.account.id), name),
        then=moving(club),
    )

    assert not isinstance(answer, Exception), answer
    assert answer.groups == 1
    with factory() as db:
        assert db.get(Account, club.account.id) is None
        assert db.get(Group, club.youth.id) is None
        assert db.get_one(Group, club.group.id).account_id == club.target.id


def test_the_log_of_a_link_stays_in_the_club(factory: sessionmaker) -> None:
    """It names the login of a member; the event of the person goes to the same group."""
    with factory() as db:
        club = Club(db)
        newcomer = make_user(db, "Nora Neu")
        person = make_person(db, db.get_one(Account, club.account.id), "2", "Neu")
        db.commit()

    def link(db: Session) -> None:
        """Links the person to the login from the group that is about to leave.

        :param db: Session of the request.
        """
        attach_user(
            db,
            db.get_one(RegisterPerson, person.id),
            db.get_one(User, newcomer.id),
            Actor.of(db.get_one(User, club.owner.id)),
            db.get_one(Group, club.group.id),
        )

    _, answer = race(factory, moving(club), link)

    assert answer is None
    with factory() as db:
        named = select(RoleAuditEntry.group_id).where(RoleAuditEntry.subject == "Nora Neu")
        assert set(db.scalars(named)) == {club.youth.id}
        events = select(ObjectEvent.group_id).where(ObjectEvent.object_id == person.id)
        assert set(db.scalars(events)) == {club.youth.id}
