# SPDX-License-Identifier: AGPL-3.0-or-later
"""Module "Mitgliederverwaltung" (#708): the card index of the members of a club.

Until now Tutti only knows users who have logged in once. The member records hold all members of
the club, also those without a login (supporters, honorary members, children), with what the
master sheet says today, and are the source of the people in the other modules (milestone
"Modul: Mitgliederverwaltung", #708 to #727). This first step brings the description, the
permissions, the module role and an empty start page; tables get the prefix ``register_`` with the
issues that need them. The card index belongs to the account (the club), the module is switched on
per group, see ``access.py``. Only the description lives here; the routes are imported when the
app asks for them.
"""

import uuid
from collections.abc import Sequence
from pathlib import Path

from fastapi import APIRouter
from sqlalchemy import or_, select, update
from sqlalchemy.orm import Session, sessionmaker

from tutti.access import GroupContext
from tutti.background import BackgroundWorker
from tutti.config import Settings
from tutti.groups.accounts import remaining_group
from tutti.history.service import suspended
from tutti.i18n import N_, _l
from tutti.models import (
    Group,
    GroupRole,
    Loan,
    Membership,
    MembershipSource,
    PlanningPerson,
    RegisterFeeRun,
    RegisterPerson,
    RegisterValue,
    RoleSource,
    User,
    membership_roles,
)
from tutti.modules import (
    MemberAdmission,
    ModuleRole,
    ModuleSpec,
    NavEntry,
    OverviewArea,
    OverviewTile,
)
from tutti.modules.mitglieder import moving, reopened  # noqa: F401  (register their listeners)
from tutti.modules.mitglieder.access import FEES, OWN, PROTOCOL, READ, SETUP, WRITE
from tutti.modules.mitglieder.fee_accounting import SOURCES as FEE_SOURCES
from tutti.modules.mitglieder.history import PERSON_HISTORY_KIND
from tutti.modules.mitglieder.lineup import suggested_instruments
from tutti.modules.mitglieder.membership_sync import adopt_group_members, sync_login
from tutti.modules.mitglieder.recorded import RECORDED, RECORDED_KINDS
from tutti.modules.mitglieder.register import ensure_default_values, ensure_non_member_statuses
from tutti.modules.mitglieder.stats import (
    STAT_FIGURES,
    overview_charts,
    overview_figures,
    stat_snapshot,
)
from tutti.modules.mitglieder.table_export import TABLE_SCHEMAS, register_tables
from tutti.modules.mitglieder.transfer import ACCOUNT_TRANSFER
from tutti.permissions import Permission


def _load_routers() -> list[APIRouter]:
    """Imports and returns the page routers of the module.

    :return: routers below ``/g/{slug}/register``
    """
    from tutti.modules.mitglieder.admission_routes import router as admission_router
    from tutti.modules.mitglieder.changes_routes import router as changes_router
    from tutti.modules.mitglieder.disclosure_routes import router as disclosure_router
    from tutti.modules.mitglieder.fee_charge_routes import router as fee_charge_router
    from tutti.modules.mitglieder.fee_routes import bank_router as fee_bank_router
    from tutti.modules.mitglieder.fee_routes import fee_router as fee_person_router
    from tutti.modules.mitglieder.fee_routes import kind_router as fee_kind_router
    from tutti.modules.mitglieder.fee_run_routes import router as fee_run_router
    from tutti.modules.mitglieder.field_routes import router as field_router
    from tutti.modules.mitglieder.field_routes import values_router as field_values_router
    from tutti.modules.mitglieder.honorary_routes import router as honorary_status_router
    from tutti.modules.mitglieder.honour_routes import catalogue_router as honour_catalogue_router
    from tutti.modules.mitglieder.honour_routes import person_router as honour_person_router
    from tutti.modules.mitglieder.honour_routes import router as honour_router
    from tutti.modules.mitglieder.joining_form_routes import router as joining_form_router
    from tutti.modules.mitglieder.label_routes import router as label_router
    from tutti.modules.mitglieder.lineup_routes import router as lineup_router
    from tutti.modules.mitglieder.link_routes import router as link_router
    from tutti.modules.mitglieder.list_routes import router as list_router
    from tutti.modules.mitglieder.own_list_routes import router as own_list_router
    from tutti.modules.mitglieder.people_routes import router as people_router
    from tutti.modules.mitglieder.period_routes import router as period_router
    from tutti.modules.mitglieder.photo_routes import router as photo_router
    from tutti.modules.mitglieder.privacy_routes import bank_log_router
    from tutti.modules.mitglieder.privacy_routes import router as privacy_router
    from tutti.modules.mitglieder.qualification_routes import (
        person_router as qualification_person_router,
    )
    from tutti.modules.mitglieder.qualification_routes import router as qualification_router
    from tutti.modules.mitglieder.qualification_routes import teacher_router
    from tutti.modules.mitglieder.register_import.history_routes import (
        router as import_history_router,
    )
    from tutti.modules.mitglieder.register_import.routes import router as import_router
    from tutti.modules.mitglieder.relation_routes import router as relation_router
    from tutti.modules.mitglieder.routes import router
    from tutti.modules.mitglieder.sheet_pdf_routes import router as sheet_pdf_router
    from tutti.modules.mitglieder.value_routes import router as value_router

    # The honour pages first: ``honours``, ``honour-catalog`` and ``people/{id}/honours`` are fixed
    # paths that no other router may take for an id
    return [
        router,
        honour_router,
        honour_catalogue_router,
        honour_person_router,
        honorary_status_router,
        qualification_router,
        qualification_person_router,
        teacher_router,
        fee_kind_router,
        fee_run_router,
        fee_charge_router,
        fee_person_router,
        fee_bank_router,
        lineup_router,
        sheet_pdf_router,
        disclosure_router,
        label_router,
        joining_form_router,
        # ``lists/own/…`` before ``lists/{list_kind}``
        own_list_router,
        list_router,
        people_router,
        link_router,
        admission_router,
        photo_router,
        relation_router,
        field_values_router,
        period_router,
        value_router,
        import_router,
        import_history_router,
        field_router,
        changes_router,
        privacy_router,
        bank_log_router,
    ]


def _load_personal_routers() -> list[APIRouter]:
    """Imports and returns the page routers of "Meine Daten" (#715).

    They are personal: a member with ``mitglieder.selbst`` reaches them without the read
    permission of the card index.

    :return: the router below ``/g/{slug}/register/me``
    """
    from tutti.modules.mitglieder.own_routes import router

    return [router]


def _load_personal_api_routers() -> list[APIRouter]:
    """Imports and returns the JSON routers of "Meine Daten" (#715).

    :return: the router below ``/api/v1/g/{slug}/register/me``
    """
    from tutti.modules.mitglieder.own_api import router

    return [router]


def _load_public_routers() -> list[APIRouter]:
    """Imports and returns the routers outside of a group path.

    :return: the claim page of the access link, which checks the club of the link itself
    """
    from tutti.modules.mitglieder.link_routes import claim_router

    return [claim_router]


def _load_api_routers() -> list[APIRouter]:
    """Imports and returns the JSON routers of the module.

    :return: routers below ``/api/v1/g/{slug}/register``
    """
    from tutti.modules.mitglieder.admission_api import router as admission_router
    from tutti.modules.mitglieder.api import router
    from tutti.modules.mitglieder.changes_api import router as changes_router
    from tutti.modules.mitglieder.consents_api import router as consents_router
    from tutti.modules.mitglieder.fee_charges_api import account_router as fee_account_router
    from tutti.modules.mitglieder.fee_charges_api import router as fee_charge_router
    from tutti.modules.mitglieder.fee_runs_api import router as fee_run_router
    from tutti.modules.mitglieder.fees_api import bank_router as fee_bank_router
    from tutti.modules.mitglieder.fees_api import fee_router as fee_person_router
    from tutti.modules.mitglieder.fees_api import kind_router as fee_kind_router
    from tutti.modules.mitglieder.fees_api import settings_router as fee_settings_router
    from tutti.modules.mitglieder.fields_api import router as fields_router
    from tutti.modules.mitglieder.fields_api import values_router as field_values_router
    from tutti.modules.mitglieder.honorary_api import router as honorary_router
    from tutti.modules.mitglieder.honours_api import due_router as honour_due_router
    from tutti.modules.mitglieder.honours_api import person_router as honour_person_router
    from tutti.modules.mitglieder.honours_api import router as honour_catalogue_router
    from tutti.modules.mitglieder.honours_api import settings_router as honour_settings_router
    from tutti.modules.mitglieder.joining_form_api import router as joining_form_router
    from tutti.modules.mitglieder.lineup_api import router as lineup_router
    from tutti.modules.mitglieder.link_api import router as link_router
    from tutti.modules.mitglieder.overview_api import router as overview_router
    from tutti.modules.mitglieder.own_lists_api import router as own_lists_router
    from tutti.modules.mitglieder.people_api import router as people_router
    from tutti.modules.mitglieder.periods_api import router as periods_router
    from tutti.modules.mitglieder.photos_api import router as photos_router
    from tutti.modules.mitglieder.privacy_api import bank_log_router
    from tutti.modules.mitglieder.privacy_api import router as privacy_router
    from tutti.modules.mitglieder.qualifications_api import (
        person_router as qualification_person_router,
    )
    from tutti.modules.mitglieder.qualifications_api import router as qualification_router
    from tutti.modules.mitglieder.qualifications_api import teacher_router
    from tutti.modules.mitglieder.register_import.api import router as import_router
    from tutti.modules.mitglieder.register_import.history_api import (
        router as import_history_router,
    )
    from tutti.modules.mitglieder.relations_api import router as relations_router
    from tutti.modules.mitglieder.sync_api import router as sync_router
    from tutti.modules.mitglieder.values_api import router as values_router

    # The link, photo, relation, honour, qualification and teacher routes first:
    # ``people/{id}/access-link``, ``…/photo``, ``…/relations``, ``…/honours``,
    # ``…/qualifications``, ``…/teacher``, ``…/fees``, ``…/fee-account`` and ``…/bank``
    # must not be read as a period kind
    return [
        router,
        values_router,
        import_router,
        import_history_router,
        fields_router,
        honour_catalogue_router,
        honour_due_router,
        honour_settings_router,
        honorary_router,
        link_router,
        admission_router,
        photos_router,
        relations_router,
        sync_router,
        overview_router,
        own_lists_router,
        qualification_router,
        qualification_person_router,
        teacher_router,
        honour_person_router,
        fee_kind_router,
        fee_settings_router,
        joining_form_router,
        fee_run_router,
        fee_charge_router,
        fee_person_router,
        fee_account_router,
        fee_bank_router,
        field_values_router,
        people_router,
        consents_router,
        periods_router,
        changes_router,
        privacy_router,
        bank_log_router,
        lineup_router,
    ]


def _on_enable(db: Session, group: Group) -> None:
    """Prepares the club when a group switches the module on: value lists and its members.

    Creates the default value lists (also "Aushilfe" and "Gast" for older lists) and takes the
    members of the group into the card index (``adopt_group_members``), so nobody loses access
    when memberships start to follow the card index. Safe to call again.

    :param db: Database session.
    :param group: The group that switched the module on; its account is the club.
    """
    # That the module is on stands in the change log, not each value it brings along (#1458)
    db.flush()
    with suspended(db):
        ensure_default_values(db, group.account)
        ensure_non_member_statuses(db, group.account)
    adopt_group_members(db, group)


def _on_disable(db: Session, group: Group) -> None:
    """Hands the register memberships and roles of a group over when it switches the module off.

    Without the module nothing keeps them in step with the card index any more, so they would
    stay behind as orphans that the sync never ends (#713). They become manual memberships and the
    roles functions gave (#714) become manual roles; the card index and the links to logins stay
    as they are. Safe to call again.

    :param db: Database session.
    :param group: The group that switched the module off.
    """
    db.execute(
        update(Membership)
        .where(Membership.group_id == group.id, Membership.source == MembershipSource.REGISTER)
        .values(source=MembershipSource.MANUAL)
    )
    # The roles functions gave stay as they are, but by hand: nothing takes them away any more
    db.execute(
        update(membership_roles)
        .where(
            membership_roles.c.source == RoleSource.REGISTER,
            membership_roles.c.membership_id.in_(
                select(Membership.id).where(Membership.group_id == group.id)
            ),
        )
        .values(source=RoleSource.MANUAL)
    )
    db.flush()


def _on_leave_account(db: Session, group: Group) -> None:
    """Cuts every link between the card index and a group that leaves the club (#1041).

    The card index stays with the club. Areas no longer stand for the group and functions give no
    role in it; loans and helpers of the group keep the name but no longer point at a person of
    another club. Objects are changed one by one, so the sync of the apps notices.

    :param db: Database session.
    :param group: The group, still in the old account.
    """
    roles = select(GroupRole.id).where(GroupRole.group_id == group.id)
    for value in db.scalars(
        select(RegisterValue).where(
            or_(RegisterValue.group_id == group.id, RegisterValue.role_id.in_(roles))
        )
    ):
        value.group_id = None
        value.role_id = None
    for loan in db.scalars(
        select(Loan).where(
            Loan.group_id == group.id, Loan.recipient_register_person_id.is_not(None)
        )
    ):
        loan.recipient_register_person_id = None
    for helper in db.scalars(
        select(PlanningPerson).where(
            PlanningPerson.group_id == group.id,
            or_(
                PlanningPerson.register_person_id.is_not(None),
                PlanningPerson.former_register_person_id.is_not(None),
            ),
        )
    ):
        helper.register_person_id = helper.former_register_person_id = None
    # Fee runs belong to the club; another group takes the place of the one that leaves (#720)
    heir = db.scalar(
        select(Group.id)
        .where(Group.account_id == group.account_id, Group.id != group.id)
        .order_by(Group.created_at, Group.id)
        .limit(1)
    )
    for run in db.scalars(select(RegisterFeeRun).where(RegisterFeeRun.group_id == group.id)):
        run.group_id = heir
    db.flush()


def _only_group_with_people(db: Session, group: Group) -> bool:
    """Tells whether nobody would reach the card index of a club any more without a group.

    :param db: Database session.
    :param group: The group.
    :return: True when it is the only group of the club and there is a person.
    """
    if remaining_group(db, group.account_id, group.id) is not None:
        return False
    people = select(RegisterPerson.id).where(RegisterPerson.account_id == group.account_id)
    return db.scalar(people.limit(1)) is not None


def _member_sheet_links(
    db: Session, ctx: GroupContext, membership_ids: set[uuid.UUID]
) -> dict[uuid.UUID, str]:
    """Links the members to their sheets, only for viewers who may read the card index (#714).

    :param db: Database session of the request.
    :param ctx: Group context of the viewer.
    :param membership_ids: Memberships of the group.
    :return: Sheet URL by membership id; a member without a record is missing.
    """
    if not ctx.can(READ):
        return {}
    rows = db.execute(
        select(Membership.id, RegisterPerson.id)
        .join(RegisterPerson, RegisterPerson.user_id == Membership.user_id)
        .where(
            Membership.id.in_(membership_ids),
            RegisterPerson.account_id == ctx.group.account_id,
        )
    )
    return {mid: f"/g/{ctx.group.slug}/register/people/{pid}" for mid, pid in rows}


def _member_admission(
    db: Session, ctx: GroupContext, users: Sequence[User]
) -> MemberAdmission | None:
    """Brings the dialog "Aufnehmen" to the member page of the group (#1375).

    :param db: Database session of the request.
    :param ctx: Group context of the viewer.
    :param users: The signed-in users the page offers.
    :return: The dialog, ``None`` for a viewer who may not take anybody in.
    """
    from tutti.modules.mitglieder.admission_routes import admission_dialog

    return admission_dialog(db, ctx, users)


def _on_login(db: Session, user: User) -> None:
    """Brings the register memberships of a user who just logged in up to date.

    :param db: Database session of the login.
    :param user: The user who logged in.
    """
    sync_login(db, user)


def _workers(factory: sessionmaker[Session], settings: Settings) -> Sequence[BackgroundWorker]:
    """Names the thread of the daily sync of the memberships (#713).

    Several of them at once are safe, the unique key of a membership lets the second one skip what
    the first made.

    :param factory: Session factory of the process.
    :param settings: Settings of the process.
    :return: The workers, not started yet.
    """
    from tutti.modules.mitglieder.sync_worker import RegisterSyncWorker

    return [RegisterSyncWorker(factory, settings)]


# Who looked at bank data (#724), for the board
BANK_LOG_ENTRY = NavEntry(
    "mitglieder-bank-log",
    _l("Bankzugriffe"),
    "journal-text",
    "/register/bank-log",
    permission=PROTOCOL,
)

MODULE = ModuleSpec(
    key="mitglieder",
    label=_l("Mitgliederverwaltung"),
    description=_l(
        "Die Kartei der Vereinsmitglieder: Stammblatt mit Foto, Anschrift und Kontakten, "
        "Status, Bereiche, Funktionen, eigene Felder, Ehrungen und Beiträge, auch für "
        "Mitglieder ohne Anmeldung. "
        "Die Kartei gehört dem Verein, alle Gruppen mit dem Modul sehen dieselbe."
    ),
    load_routers=_load_routers,
    load_public_routers=_load_public_routers,
    load_api_routers=_load_api_routers,
    # "Meine Daten" (#715): reachable with mitglieder.selbst alone, no read permission needed
    load_personal_routers=_load_personal_routers,
    load_personal_api_routers=_load_personal_api_routers,
    # "Mitgliederwart" holds everything but the fees, which the treasurer keeps (decision of
    # 14.12.2026); the board holds every right anyway
    roles=(
        ModuleRole("mitglieder", N_("Mitgliederwart"), without=frozenset({FEES, PROTOCOL})),
        # The treasurer of the bookkeeping (#691) reads the card index and keeps the fees
        # (decision of 14.12.2026)
        ModuleRole("kassier", N_("Kassier"), only=frozenset({READ, FEES})),
    ),
    permissions=(
        Permission(READ, _l("Mitgliederliste und Stammblätter ohne Bankdaten ansehen")),
        Permission(
            WRITE, _l("Mitglieder anlegen und ändern, Zugangslinks erzeugen"), for_committee=False
        ),
        Permission(
            FEES,
            _l("Beiträge, Bankdaten, SEPA-Mandate und Lastschriften verwalten"),
            for_committee=False,
        ),
        Permission(
            SETUP,
            _l("Wertelisten, Ehrungskatalog, eigene Felder und Import einrichten"),
            for_committee=False,
        ),
        Permission(
            PROTOCOL,
            _l("Zugriffsprotokoll der Bankdaten ansehen"),
            for_committee=False,
        ),
        # Members keep their contact data themselves; no reading of other people's sheets
        Permission(
            OWN,
            _l("Eigenes Stammblatt ansehen, Kontaktdaten und Weitergabe pflegen"),
            for_members=True,
            personal=True,
            for_every_role=True,
        ),
    ),
    read_permission=READ,
    nav=(
        NavEntry("mitglieder", _l("Übersicht"), "grid", "/register", exact=True),
        NavEntry("mitglieder-people", _l("Mitglieder"), "people", "/register/people"),
        # The lists and forms to print (#723), used every week and so an entry of their own (#1437)
        NavEntry("mitglieder-lists", _l("Listen"), "list-ul", "/register/lists"),
        # Honours falling due in a year (#717)
        NavEntry("mitglieder-honours", _l("Ehrungen"), "award", "/register/honours"),
        # Qualifications and proofs that end soon (#718)
        NavEntry(
            "mitglieder-qualifications",
            _l("Qualifikationen"),
            "patch-check",
            "/register/qualifications",
        ),
        # Fee runs, direct debits and what members owe (#720)
        NavEntry(
            "mitglieder-fees",
            _l("Beiträge"),
            "cash-coin",
            "/register/fee-runs",
            permission=FEES,
            also_active=("/register/fee-charges",),
        ),
        # What members changed on their own sheets (#715), for the keeper
        NavEntry(
            "mitglieder-changes",
            _l("Geänderte Daten"),
            "pencil-square",
            "/register/changes",
            permission=WRITE,
        ),
        # The own master sheet (#715), also for members who may not read the card index
        NavEntry(
            "mitglieder-own",
            _l("Meine Daten"),
            "person-vcard",
            "/register/me",
            permission=OWN,
            mine=True,
            description=_l("Deine Angaben im Verein: Anschrift, Kontakte und Einwilligungen."),
        ),
    ),
    nav_icon="person-vcard",
    # Setting the module up belongs to the administration (decision of 07.12.2026, #593)
    admin_nav=(
        NavEntry(
            "mitglieder-values",
            _l("Wertelisten"),
            "list-check",
            "/register/values",
            permission=SETUP,
        ),
        # Custom fields of the master sheet (#716)
        NavEntry(
            "mitglieder-fields",
            _l("Eigene Felder"),
            "input-cursor-text",
            "/register/fields",
            permission=SETUP,
        ),
        # Lists of another program, e.g. Commusic (#722)
        NavEntry(
            "mitglieder-import",
            _l("Import"),
            "upload",
            "/register/import",
            permission=SETUP,
        ),
        # What the club charges per person (#719); the amounts need no secrecy, the bank data do
        NavEntry(
            "mitglieder-fee-kinds",
            _l("Beitragsarten"),
            "cash-coin",
            "/register/fee-kinds",
            permission=SETUP,
        ),
        # The declaration of joining on paper, for each legal entity (#1429)
        NavEntry(
            "mitglieder-joining-forms",
            _l("Beitrittserklärung"),
            "file-earmark-person",
            "/register/joining-forms",
            permission=SETUP,
        ),
        BANK_LOG_ENTRY,
        # The honours a club hands out and their rules (#717)
        NavEntry(
            "mitglieder-honour-catalog",
            _l("Ehrungskatalog"),
            "award",
            "/register/honour-catalog",
            permission=SETUP,
        ),
        # Retention periods and erasure of leavers (#724)
        NavEntry(
            "mitglieder-privacy",
            _l("Datenschutz"),
            "shield-check",
            "/register/privacy",
            permission=SETUP,
        ),
    ),
    # What a fee run collected is proposed to the books (#720)
    accounting_sources=FEE_SOURCES,
    overview_areas=(OverviewArea("mitglieder", _l("Mitgliederverwaltung"), "person-vcard"),),
    tiles=(
        OverviewTile(
            _l("Mitgliederverwaltung"),
            "/register",
            icon="person-vcard",
            description=_l("Die Kartei der Mitglieder des Vereins."),
            area="mitglieder",
            key="mitglieder",
        ),
        OverviewTile(
            _l("Mitglieder"),
            "/register/people",
            icon="people",
            description=_l("Liste mit Suche und Filtern, Stammblatt jedes Mitglieds."),
            area="mitglieder",
            key="mitglieder-people",
        ),
        OverviewTile(
            _l("Listen"),
            "/register/lists",
            icon="list-ul",
            description=_l("Adressen, Telefon, Geburtstage und Formulare zum Ausdrucken."),
            area="mitglieder",
            key="mitglieder-lists",
        ),
        # Every menu entry has a tile (#856)
        OverviewTile(
            _l("Ehrungen"),
            "/register/honours",
            icon="award",
            description=_l("Wer in einem Jahr eine Ehrung erreicht, vorsehen und verleihen."),
            area="mitglieder",
            key="mitglieder-honours",
        ),
        OverviewTile(
            _l("Qualifikationen"),
            "/register/qualifications",
            icon="patch-check",
            description=_l("Abzeichen, Kurse und Nachweise der Mitglieder, ablaufende zuerst."),
            area="mitglieder",
            key="mitglieder-qualifications",
        ),
        OverviewTile(
            _l("Beiträge"),
            "/register/fee-runs",
            permission=FEES,
            icon="cash-coin",
            description=_l("Beiträge berechnen, per Lastschrift einziehen, Zahlungen eintragen."),
            area="mitglieder",
            key="mitglieder-fees",
        ),
        OverviewTile(
            _l("Geänderte Daten"),
            "/register/changes",
            permission=WRITE,
            icon="pencil-square",
            description=_l("Was Mitglieder an ihrem eigenen Stammblatt geändert haben."),
            area="mitglieder",
            key="mitglieder-changes",
        ),
    ),
    template_dir=Path(__file__).parent / "templates",
    stat_figures=STAT_FIGURES,
    stat_snapshot=stat_snapshot,
    overview_figures=overview_figures,
    overview_charts=overview_charts,
    table_export=register_tables,
    table_schemas=TABLE_SCHEMAS,
    export_permission=SETUP,
    export_rights=(WRITE, PROTOCOL, FEES),
    history_kinds=(PERSON_HISTORY_KIND, *RECORDED_KINDS),
    recorded=RECORDED,
    separate_logs=(BANK_LOG_ENTRY,),
    account_transfer=ACCOUNT_TRANSFER,
    on_enable=_on_enable,
    on_disable=_on_disable,
    on_leave_account=_on_leave_account,
    only_group_with_data=_only_group_with_people,
    on_login=_on_login,
    workers=_workers,
    # Memberships of the groups with the module come from the card index only (#713)
    manages_members=True,
    member_sheet_links=_member_sheet_links,
    member_admission=_member_admission,
    suggested_instruments=suggested_instruments,
)
