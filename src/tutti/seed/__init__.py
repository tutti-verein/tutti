# SPDX-License-Identifier: AGPL-3.0-or-later
"""Fills a development or demo database with invented demo data: python -m tutti.seed

Groups of the default account, Stadtkapelle Beispielstadt (concert band) and Brassband
Musterhausen, each with every module switched on and a little of everything the app can show:

- ``members``: invented members with their instruments (they cannot log in),
- ``noten``: score sets with lineup and synthetic parts, a comment, purchase data with receipt,
  an upcoming and a played setlist, an overdue and a returned loan, printed parts musicians still
  need in every state (#1467),
- ``forscore``: in Beispielstadt, a forScore backup compared with the stock (fields filled, a
  draft setlist with a hint line for a piece that is not in the stock),
- ``inventar``: items of every area with maintenance, a stocktaking, photos, an invoice, a
  uniform set, issued items, a handover of which only the tuba is back (the receipt of a return,
  #423) and, from Beispielstadt to Musterhausen, a shared category; in Beispielstadt the member
  with the clarinet has reported damage with a photo (#425), still open,
- ``loans``: in Beispielstadt, invented loan terms for instruments and clothing (#419) and
  lines to sign on the slip with the guardian line (#420); Musterhausen prints none; in both
  groups the issued uniform set is confirmed in the app (#421), the clarinet is not yet; the
  members with issued items hold the own role "Ausrüstung" (``inventar.eigene``),
- ``organisation``: in Beispielstadt this year's and last year's summer festival with work packages,
  tasks in every status, times of day, milestones in every state and dependencies with a date
  hint (#445); in Musterhausen a project in draft (#442),
- ``ausschuss``: a committee with seats, rubrics, a template, two closed, a running and a planned
  meeting with decisions, tasks and topics (#592),
- ``mitglieder``: the card index of the club (#709), written once for the account: twelve invented
  people with running and ended statuses, areas, functions, instruments and contacts,
- ``buchhaltung``: the books of the club (#692), written once and led by Beispielstadt: chart of
  accounts, bank account and cash box, cost centers, entries with invoices, drafts, proposals from
  the purchases of the groups, a closed and a running audit by two members (#704); left out in an
  account with groups besides the demo ones, whose books are real (#1142),
- ``foerderverein``: the friends' association of the club with books of its own in the same
  account (#1390), led by a small group that has nothing but the bookkeeping; left out with the
  books of the club,
- ``kassen``: the cash registers of an event of the last days and of the next festival (#698),
  counted, split, confirmed and proposed to the books,
- ``importer``: an import job in Beispielstadt waiting for review, the last and optional step,
- ``figures``: eight weeks of statistics.

Exampleton Community Band (#576) gets the same as Beispielstadt, in English (``language``), so
visitors and the reviewers of the app stores see an English demo; the interface language follows
the browser or the user menu.

The demo (``tutti.demo.reset``) and ``make seed`` use the same seed; the demo users of
``tutti.demo.users`` are added afterwards. All titles, names and files are invented, the PDFs and
photos are drawn by ``samples``. Running it twice changes nothing: groups that exist are skipped.

Everything but the import is written in one transaction, so a failure leaves no half demo behind
(the demo would otherwise refuse to start on a database with data but without its marker). The
import commits on its own, as in the worker; when it fails, the job is marked as failed and the
demo is complete otherwise.
"""

import logging
import random
import uuid

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from tutti.accounting_sources import watch  # also registers the proposals from purchases (#697)
from tutti.config import Settings, get_settings
from tutti.db import SETTINGS, make_engine
from tutti.demo.users import FRIENDS_SLUG
from tutti.filestore import file_store
from tutti.groups.accounts import default_account
from tutti.groups.roles import create_standard_roles
from tutti.models import AccountingCostCenter, Group, Piece, PlanningProject
from tutti.modules import MODULES
from tutti.modules.leading import claim_free
from tutti.modules.mitglieder.register import ensure_default_values
from tutti.quotas.reconcile import refresh_storage
from tutti.seed.ausschuss import seed_committee
from tutti.seed.buchhaltung import seed_accounting
from tutti.seed.change_log import acting_as, demo_members, seed_change_log
from tutti.seed.figures import seed_downloads, seed_history
from tutti.seed.foerderverein import seed_friends, seed_friends_fees
from tutti.seed.forscore import seed_forscore_sync
from tutti.seed.importer import seed_import
from tutti.seed.inventar import (
    seed_damage_report,
    seed_inventory,
    seed_inventory_extras,
    seed_returned_handover,
    seed_share,
    seed_stock_loans,
)
from tutti.seed.kassen import seed_cash_registers
from tutti.seed.language import ENGLISH_GROUPS
from tutti.seed.loans import (
    seed_confirmations,
    seed_equipment_role,
    seed_loan_terms,
    seed_slip_signatures,
)
from tutti.seed.members import seed_members
from tutti.seed.mitglieder import (
    demo_register,
    other_people,
    seed_register,
    seed_register_bank_log,
    seed_register_extras,
    seed_register_fee_runs,
    seed_register_fees,
    seed_register_helpers,
    seed_register_honours,
    seed_register_loans,
    seed_register_own_lists,
    seed_register_qualifications,
    seed_register_relations,
    seed_register_retention,
    seed_register_start,
)
from tutti.seed.noten import (
    PIECES,
    ensure_pieces,
    seed_folder_exports,
    seed_part_requests,
    seed_score_loans,
    seed_scores,
    seed_setlists,
)
from tutti.seed.organisation import seed_organisation

logger = logging.getLogger(__name__)

GROUPS = [
    ("beispielstadt", "Stadtkapelle Beispielstadt e.V."),
    ("musterhausen", "Brassband Musterhausen"),
    # English content for visitors and the app review (#576), see ``language``
    ("exampleton", "Exampleton Community Band"),
]
# Groups that show everything: the import job, the forScore comparison, the loan terms, the lines
# to sign and the damage report. Beispielstadt in German, Exampleton in English (#576)
FULL_GROUPS = frozenset({"beispielstadt", "exampleton"})
# The group that shares its sound equipment with the other one
SHARE = ("beispielstadt", "musterhausen")
# Items a group does not own: the brass band borrows the sound equipment of the concert band
BORROWED = {"musterhausen": frozenset({"Aktivlautsprecher"})}


def own_groups(db: Session) -> int:
    """Counts the groups of the default account that are not part of the demo.

    With one of them the account belongs to a real club: its books are one for all groups, so the
    demo leaves the bookkeeping alone (#1142).

    :param db: Database session.
    :return: How many there are.
    """
    demo = [*(slug for slug, _name in GROUPS), FRIENDS_SLUG]
    return (
        db.scalar(
            select(func.count(Group.id)).where(
                Group.account_id == default_account(db).id, Group.slug.not_in(demo)
            )
        )
        or 0
    )


def seed_group(
    db: Session, settings: Settings, slug: str, name: str, pieces: list[Piece], number: int
) -> Group:
    """Creates one group with members, music and inventory; the caller commits.

    :param db: Database session.
    :param settings: Settings naming the file store.
    :param slug: Slug of the new group.
    :param name: Display name of the new group.
    :param pieces: Pieces in the order of ``PIECES``, English ones for an English group.
    :param number: Position of the group in ``GROUPS``, seeds its random numbers.
    :return: The new group.
    """
    rng = random.Random(number)
    store = file_store(settings)
    group = Group(slug=slug, name=name, account_id=default_account(db).id)
    db.add(group)
    db.flush()
    # The demo groups show every module, also those new groups start without. A module that runs in
    # one group of the account only (the bookkeeping) goes to the first one, Beispielstadt, and to
    # none beside groups of a real club (#1142)
    real_club = own_groups(db) > 0
    group.enabled_modules = claim_free(
        db, group, [module.key for module in MODULES if not (real_club and module.single_group)]
    )
    db.flush()
    create_standard_roles(db, group)
    members = seed_members(db, group, rng)

    # The history names the first member, as if they had entered everything (#1458)
    with acting_as(db, members, 0):
        score_sets = seed_scores(db, settings, store, group, pieces)
        seed_score_loans(db, group, score_sets, members, rng)
        seed_part_requests(db, group, score_sets, members)
        seed_inventory(db, group, BORROWED.get(slug, frozenset()))
        seed_inventory_extras(db, settings, group, members, rng)
        seed_returned_handover(db, group, members)
        seed_stock_loans(db, group, members)
        seed_setlists(db, group, score_sets)
        if members:
            # The first member is the one the demo logs in as
            seed_folder_exports(db, group, members[0][1])
        if slug in FULL_GROUPS:
            seed_forscore_sync(db, group)
            seed_loan_terms(db, group)
            seed_slip_signatures(group)
            seed_damage_report(db, settings, group)
        # After the terms, so the confirmation copies them (#421)
        seed_confirmations(db, group)
        # So the members with issued items reach "Meine Ausrüstung" and confirm there
        seed_equipment_role(db, group)
        seed_organisation(db, settings, group, members)
        seed_committee(db, settings, group, members)
    seed_downloads(db, group, rng)
    db.flush()
    return group


def seed_groups(
    db: Session, settings: Settings, missing: list[tuple[int, str, str]], created: list[Group]
) -> None:
    """Creates the missing groups, the share between them and their statistics, without commit.

    :param db: Database session, the caller commits or rolls back.
    :param settings: Settings naming the file store.
    :param missing: Position, slug and name of each group to create.
    :param created: Filled with the new groups as they come, so the caller can clean up files.
    """
    # Pieces only in the languages of the groups created now, so a run that adds only German
    # groups leaves no English pieces in the account
    languages = {slug in ENGLISH_GROUPS for _number, slug, _name in missing}
    pieces = {language: ensure_pieces(db, english=language) for language in sorted(languages)}
    for number, slug, name in missing:
        pieces_of_group = pieces[slug in ENGLISH_GROUPS]
        created.append(seed_group(db, settings, slug, name, pieces_of_group, number))
    by_slug = {group.slug: group for group in db.scalars(select(Group))}
    # What belongs to the whole club is entered by the first member of the first group (#1458)
    leading = by_slug.get(SHARE[0])
    with acting_as(db, demo_members(db, leading) if leading is not None else [], 0):
        # One card index per club, after all groups exist: its areas are the groups of the account
        demo = demo_register(db, default_account(db), [slug for slug, _name in GROUPS])
        seed_register(db, demo)
        seed_register_extras(db, settings, demo)
        seed_register_own_lists(db, demo)
        seed_register_relations(db, demo)
        seed_register_honours(db, demo)
        seed_register_qualifications(db, demo)
        seed_register_fees(db, settings, demo)
        seed_register_helpers(db, demo)
        seed_register_loans(db, demo)
        seed_register_retention(db, demo)
        seed_register_bank_log(db, demo)
        seed_register_start(db, demo)
        # The books belong to the club too; the group that leads them holds the festival they name
        demo_books = own_groups(db) == 0
        if demo_books and SHARE[0] in by_slug and by_slug[SHARE[0]] in created:
            seed_accounting(db, settings, by_slug[SHARE[0]])
        # After the books, so the closed run proposes its entry (#720)
        seed_register_fee_runs(db, settings, demo)
        # After the books, whose accounts the cash registers name (#698)
        for group in created:
            if group.slug in FULL_GROUPS:
                seed_cash_registers(db, settings, group, demo_books)
        # Last of the books, so the purchases and events of the club are in its own already (#1390)
        if demo_books and SHARE[0] in by_slug and by_slug[SHARE[0]] in created:
            friends = seed_friends(db, settings, by_slug[SHARE[0]])
            if friends is not None and demo.fresh:
                seed_friends_fees(db, settings, by_slug[SHARE[0]], friends)
            # Its group is an area of the shared card index, like every group of the account
            ensure_default_values(db, default_account(db))
    owner, recipient = (by_slug.get(slug) for slug in SHARE)
    if owner in created and recipient is not None:
        seed_share(db, owner, recipient)
    # Receipts of score sets have no row event that books them, the others do; booked before the
    # snapshot, so the storage history counts them
    refresh_storage(db, file_store(settings), default_account(db).id)
    seed_history(db, created)
    if not demo_books:
        # The purchases of the demo are no proposals for the books of the real club, and its events
        # no cost centers there: closing a cash register makes one. Nobody has seen them yet, so
        # they go without a deletion record
        db.flush()
        watch.drop_noted(db)
        projects = select(PlanningProject.id).where(
            PlanningProject.group_id.in_([group.id for group in created])
        )
        db.execute(
            delete(AccountingCostCenter).where(
                AccountingCostCenter.planning_project_id.in_(projects)
            )
        )


def seed(db: Session, settings: Settings) -> int:
    """Creates the demo groups that are still missing, together with their data.

    :param db: Open database session, committed here.
    :param settings: Settings naming the file store for parts, photos and receipts.
    :return: Number of groups created, 0 when all already existed.
    """
    db.info[SETTINGS] = settings
    existing_slugs = set(db.scalars(select(Group.slug)))
    missing = [
        (number, slug, name)
        for number, (slug, name) in enumerate(GROUPS)
        if slug not in existing_slugs
    ]
    if not missing:
        return 0

    created: list[Group] = []
    try:
        seed_groups(db, settings, missing, created)
        group_ids = [group.id for group in created]
        db.commit()
    except Exception:
        group_ids = [group.id for group in created if group.id is not None]
        db.rollback()
        remove_files(settings, group_ids)
        raise
    for importer in [group for group in created if group.slug in FULL_GROUPS]:
        with acting_as(db, demo_members(db, importer), 0):
            try_import(db, settings, importer)
    # Last, so these changes are the newest of each group
    for group in created:
        seed_change_log(db, group)
    db.commit()
    return len(group_ids)


def remove_files(settings: Settings, group_ids: list[uuid.UUID]) -> None:
    """Deletes the files a failed seed wrote for groups that were rolled back.

    :param settings: Settings naming the file store.
    :param group_ids: Ids the new groups had.
    """
    store = file_store(settings)
    for group_id in group_ids:
        store.delete_prefix(str(group_id))


def try_import(db: Session, settings: Settings, group: Group) -> None:
    """Runs the demo import; a failure is logged and leaves the rest of the demo as it is.

    :param db: Database session.
    :param settings: Settings naming the file store.
    :param group: The group with the import.
    """
    try:
        seed_import(db, settings, group)
    except Exception:  # noqa: BLE001 - the demo works without its sample import
        db.rollback()
        logger.exception("Demo import of group %s failed", group.slug)


def main() -> None:
    """Seeds the database configured in the environment and prints the result."""
    settings = get_settings()
    engine = make_engine(settings.database_url)
    with Session(engine) as db:
        created_groups = seed(db, settings)
        others = other_people(db, default_account(db)) if created_groups else 0
        real_club = bool(created_groups) and own_groups(db) > 0
    print(f"Demo-Gruppen angelegt: {created_groups}")
    if others:
        print(
            f"Mitgliederkartei: {others} vorhandene Personen nicht verändert, die Demo-Mitglieder"
            " stehen daneben. Eigene Felder, Beitragsarten, Ehrungen und die Löschfrist der Demo"
            " wurden ausgelassen."
        )
    if real_club:
        print("Buchhaltung: ausgelassen, weil es außer den Demo-Gruppen weitere Gruppen gibt.")


__all__ = ["FULL_GROUPS", "GROUPS", "PIECES", "main", "seed", "seed_inventory"]
