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
from collections.abc import Callable
from pathlib import Path

from fastapi import APIRouter, FastAPI
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from tutti.access import GroupContext
from tutti.i18n import N_, _l
from tutti.models import (
    Group,
    Membership,
    MembershipSource,
    RegisterPerson,
    RoleSource,
    User,
    membership_roles,
)
from tutti.modules import ModuleRole, ModuleSpec, NavEntry, OverviewArea, OverviewTile
from tutti.modules.mitglieder.access import FEES, OWN, PROTOCOL, READ, SETUP, WRITE
from tutti.modules.mitglieder.history import PERSON_HISTORY_KIND
from tutti.modules.mitglieder.membership_sync import adopt_group_members, sync_login
from tutti.modules.mitglieder.register import ensure_default_values, ensure_non_member_statuses
from tutti.modules.mitglieder.stats import (
    STAT_FIGURES,
    overview_charts,
    overview_figures,
    stat_snapshot,
)
from tutti.modules.mitglieder.table_export import TABLE_SCHEMAS, register_tables
from tutti.permissions import Permission


def _load_routers() -> list[APIRouter]:
    """Imports and returns the page routers of the module.

    :return: routers below ``/g/{slug}/register``
    """
    from tutti.modules.mitglieder.changes_routes import router as changes_router
    from tutti.modules.mitglieder.disclosure_routes import router as disclosure_router
    from tutti.modules.mitglieder.fee_routes import bank_router as fee_bank_router
    from tutti.modules.mitglieder.fee_routes import fee_router as fee_person_router
    from tutti.modules.mitglieder.fee_routes import kind_router as fee_kind_router
    from tutti.modules.mitglieder.field_routes import router as field_router
    from tutti.modules.mitglieder.field_routes import values_router as field_values_router
    from tutti.modules.mitglieder.honour_routes import catalogue_router as honour_catalogue_router
    from tutti.modules.mitglieder.honour_routes import person_router as honour_person_router
    from tutti.modules.mitglieder.honour_routes import router as honour_router
    from tutti.modules.mitglieder.label_routes import router as label_router
    from tutti.modules.mitglieder.lineup_routes import router as lineup_router
    from tutti.modules.mitglieder.link_routes import router as link_router
    from tutti.modules.mitglieder.list_routes import router as list_router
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
        qualification_router,
        qualification_person_router,
        teacher_router,
        fee_kind_router,
        fee_person_router,
        fee_bank_router,
        lineup_router,
        sheet_pdf_router,
        disclosure_router,
        label_router,
        list_router,
        people_router,
        link_router,
        photo_router,
        relation_router,
        field_values_router,
        period_router,
        value_router,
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
    from tutti.modules.mitglieder.api import router
    from tutti.modules.mitglieder.changes_api import router as changes_router
    from tutti.modules.mitglieder.consents_api import router as consents_router
    from tutti.modules.mitglieder.fees_api import bank_router as fee_bank_router
    from tutti.modules.mitglieder.fees_api import fee_router as fee_person_router
    from tutti.modules.mitglieder.fees_api import kind_router as fee_kind_router
    from tutti.modules.mitglieder.fees_api import settings_router as fee_settings_router
    from tutti.modules.mitglieder.fields_api import router as fields_router
    from tutti.modules.mitglieder.fields_api import values_router as field_values_router
    from tutti.modules.mitglieder.honours_api import due_router as honour_due_router
    from tutti.modules.mitglieder.honours_api import person_router as honour_person_router
    from tutti.modules.mitglieder.honours_api import router as honour_catalogue_router
    from tutti.modules.mitglieder.lineup_api import router as lineup_router
    from tutti.modules.mitglieder.link_api import router as link_router
    from tutti.modules.mitglieder.overview_api import router as overview_router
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
    from tutti.modules.mitglieder.relations_api import router as relations_router
    from tutti.modules.mitglieder.sync_api import router as sync_router
    from tutti.modules.mitglieder.values_api import router as values_router

    # The link, photo, relation, honour, qualification and teacher routes first:
    # ``people/{id}/access-link``, ``…/photo``, ``…/relations``, ``…/honours``,
    # ``…/qualifications``, ``…/teacher``, ``…/fees`` and ``…/bank`` must not be read as a
    # period kind
    return [
        router,
        values_router,
        fields_router,
        honour_catalogue_router,
        honour_due_router,
        link_router,
        photos_router,
        relations_router,
        sync_router,
        overview_router,
        qualification_router,
        qualification_person_router,
        teacher_router,
        honour_person_router,
        fee_kind_router,
        fee_settings_router,
        fee_person_router,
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


def _on_login(db: Session, user: User) -> None:
    """Brings the register memberships of a user who just logged in up to date.

    :param db: Database session of the login.
    :param user: The user who logged in.
    """
    sync_login(db, user)


def _start_workers(app: FastAPI) -> Callable[[], None] | None:
    """Starts the thread of the daily sync of the memberships (#713).

    It follows ``IMPORT_WORKER`` like the other background jobs: with several instances it runs in
    the worker process (``python -m tutti.worker``) instead. Several threads at once are safe, the
    unique key of a membership lets the second one skip what the first made.

    :param app: The app, its state holds the settings and the session factory.
    :return: Function that stops the thread, ``None`` when ``IMPORT_WORKER`` is off.
    """
    from tutti.modules.mitglieder.sync_worker import RegisterSyncWorker

    if not app.state.settings.import_worker:
        return None
    worker = RegisterSyncWorker(app.state.session_factory, app.state.settings)
    worker.start()
    return worker.stop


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
    role=ModuleRole("mitglieder", N_("Mitgliederwart"), without=frozenset({FEES, PROTOCOL})),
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
        # Honours falling due in a year (#717)
        NavEntry("mitglieder-honours", _l("Ehrungen"), "award", "/register/honours"),
        # Qualifications and proofs that end soon (#718)
        NavEntry(
            "mitglieder-qualifications",
            _l("Qualifikationen"),
            "patch-check",
            "/register/qualifications",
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
        # What the club charges per person (#719); the amounts need no secrecy, the bank data do
        NavEntry(
            "mitglieder-fee-kinds",
            _l("Beitragsarten"),
            "cash-coin",
            "/register/fee-kinds",
            permission=SETUP,
        ),
        # Who looked at bank data (#724), for the board
        NavEntry(
            "mitglieder-bank-log",
            _l("Bankzugriffe"),
            "journal-text",
            "/register/bank-log",
            permission=PROTOCOL,
        ),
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
    history_kinds=(PERSON_HISTORY_KIND,),
    on_enable=_on_enable,
    on_disable=_on_disable,
    on_login=_on_login,
    start_workers=_start_workers,
    # Memberships of the groups with the module come from the card index only (#713)
    manages_members=True,
    member_sheet_links=_member_sheet_links,
)
