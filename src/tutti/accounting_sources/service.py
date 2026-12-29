# SPDX-License-Identifier: AGPL-3.0-or-later
"""Finds the sources of the modules and asks the bookkeeping what became of them (#697).

The state of a purchase ("Vorschlag offen", "gebucht am …") is shown to everybody who may edit the
purchase; the number of the entry, the link to it and the reason of a rejection only to those who
may read the books (decision of 22.12.2026). That right is the one in the leading group, which is
often another group than that of the purchase.
"""

import uuid
from collections.abc import Collection, Iterable, Sequence
from dataclasses import dataclass, replace
from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from tutti.access import GroupContext, may_in_group
from tutti.accounting_sources.kinds import (
    AccountingSource,
    AccountingTarget,
    BookingChoices,
    IncomingPayment,
    SourceFacts,
    SourceState,
    SourceStatus,
)
from tutti.models import Group
from tutti.modules import MODULES, ModuleSpec, enabled_modules, module_enabled
from tutti.modules.leading import leader_of_books, leading_group


@dataclass(frozen=True)
class ShownState:
    """The state of a source as a member may see it.

    :param state: The state, without number, link and reason for those who may not read the books.
    :param url: Page of the entry or the proposal in the leading group, empty without the right.
    :param missing: ``amount`` or ``day`` when the source lacks it and so gets no proposal.
    """

    state: SourceState
    url: str = ""
    missing: str = ""


def all_sources() -> tuple[AccountingSource, ...]:
    """Lists the sources of all modules, whether or not a group has them on.

    :return: Sources in registry order.
    """
    return tuple(source for module in MODULES for source in module.accounting_sources)


def source_of(kind: str) -> AccountingSource | None:
    """Finds a source by its stored kind.

    :param kind: ``<module>.<object>``.
    :return: The source, ``None`` for an unknown kind.
    """
    return next((source for source in all_sources() if source.kind == kind), None)


def bookkeeping() -> tuple[ModuleSpec, AccountingTarget] | None:
    """Finds the module that keeps the books.

    :return: Its spec and interface, ``None`` in an instance without one.
    """
    for module in MODULES:
        if module.accounting_target is not None:
            return module, module.accounting_target
    return None


def _allowed(db: Session, ctx: GroupContext, group: Group, permission: str) -> bool:
    """Tells whether the member of a request has a permission in another group of the club.

    :param db: Database session.
    :param ctx: Group context of the request.
    :param group: The group that matters, e.g. the one that leads the books.
    :param permission: Permission needed there.
    :return: Whether they have it; ``False`` for somebody who is no member there.
    """
    if group.id == ctx.group.id:
        return ctx.can(permission)
    return may_in_group(db, ctx.user, group, permission, assistant=ctx.assistant)


def switched_on(group: Group, source: AccountingSource) -> bool:
    """Tells whether a group has the module of a source on.

    :param group: The group.
    :param source: The source.
    :return: Whether its pages exist there.
    """
    return any(source in module.accounting_sources for module in enabled_modules(group))


def page_urls(
    db: Session, ctx: GroupContext, found: Iterable[tuple[AccountingSource, SourceFacts]]
) -> dict[uuid.UUID, str]:
    """Builds the links from the books to the purchases, for those who may open them.

    :param db: Database session.
    :param ctx: Group context of the request, in the leading group.
    :param found: Sources of the same club with their facts.
    :return: Path by id of the source; one the member may not open is left out.
    """
    rows = list(found)
    groups = {
        group.id: group
        for group in db.scalars(
            select(Group).where(Group.id.in_({fact.group_id for _, fact in rows}))
        )
    }
    # Once per kind and group, a page has many purchases of the same ones
    asked = {(source.kind, fact.group_id): source for source, fact in rows}
    allowed = {
        (kind, group_id): switched_on(groups[group_id], source)
        and _allowed(db, ctx, groups[group_id], source.read_permission)
        for (kind, group_id), source in asked.items()
    }
    return {
        fact.id: f"/g/{groups[fact.group_id].slug}{fact.path}"
        for source, fact in rows
        if allowed[source.kind, fact.group_id]
    }


def booking_choices(db: Session, group: Group) -> BookingChoices | None:
    """Lists what a source of income of a group may suggest for its entry (#698).

    :param db: Database session.
    :param group: Group of the source.
    :return: Ledger accounts, money accounts, tax areas and tax keys, ``None`` while the club keeps
        no books.
    """
    books = bookkeeping()
    if books is None:
        return None
    module, target = books
    leader = leading_group(db, group, module.key)
    if leader is None or not module_enabled(leader, module.key):
        return None
    return target.choices(db, group.books_id)


def incoming_payments(
    db: Session,
    ctx: GroupContext,
    since: date | None = None,
    books_id: uuid.UUID | None = None,
) -> Sequence[IncomingPayment]:
    """Lists the money that came in, for a module that waits for payments (#720).

    :param db: Database session.
    :param ctx: Group context of the request.
    :param since: First day, all when left out.
    :param books_id: Books of the account whose statements count, those of the group when left out.
    :return: Transactions of the statements; none while the club keeps no books or for a member
        who may not read them.
    """
    books = bookkeeping()
    if books is None:
        return ()
    module, target = books
    books_id = books_id or ctx.group.books_id
    leader = leader_of_books(db, books_id, module.key)
    if leader is None or not module_enabled(leader, module.key):
        return ()
    if not _allowed(db, ctx, leader, target.permission):
        return ()
    return target.incoming(db, books_id, since)


def _missing(fact: SourceFacts) -> str:
    """Names what a source lacks to be proposed.

    :param fact: The source.
    :return: ``amount``, ``day`` or nothing.
    """
    if not fact.amount:
        return "amount"
    return "" if fact.occurred_on else "day"


def _shown(state: SourceState, reader: bool, leader: Group) -> ShownState:
    """Leaves out of a state what only readers of the books may see.

    :param state: What became of the source.
    :param reader: Whether the member may read the books.
    :param leader: Group that leads them.
    :return: The state to show.
    """
    if not reader:
        return ShownState(replace(state, number="", entry_id=None, proposal_id=None, reason=""))
    url = ""
    if state.entry_id is not None:
        url = f"/g/{leader.slug}/accounting/entries/{state.entry_id}"
    elif state.proposal_id is not None:
        url = f"/g/{leader.slug}/accounting/proposals/{state.proposal_id}"
    return ShownState(state, url)


def states_of(
    db: Session, ctx: GroupContext, kind: str, source_ids: Collection[uuid.UUID]
) -> dict[uuid.UUID, ShownState] | None:
    """Tells what became of sources of the group, for their pages and the API.

    :param db: Database session.
    :param ctx: Group context of the request.
    :param kind: Kind of the sources.
    :param source_ids: Their ids; the ones of another group are left out like unknown ones, for
        sources that belong to the club only the ones of another club. One that names its books
        itself is looked up there, and only who may read those sees the details.
    :return: State by id, ``none`` for a source without a proposal. ``None`` when there is nothing
        to say: the club keeps no books or the member may not edit such sources.
    """
    source, books = source_of(kind), bookkeeping()
    if source is None or books is None or not ctx.can(source.permission):
        return None
    if not switched_on(ctx.group, source):
        return None
    own: dict[uuid.UUID, dict[uuid.UUID, SourceFacts]] = {ctx.group.books_id: {}}
    for books_id, fact in _own_facts(db, ctx, source, source_ids):
        own.setdefault(books_id, {})[fact.id] = fact
    module, target = books
    shown, kept = {}, False
    for books_id, facts in own.items():
        leader = leader_of_books(db, books_id, module.key)
        if leader is None or not module_enabled(leader, module.key):
            continue
        kept = True
        found = target.states(db, books_id, kind, facts)
        reader = _allowed(db, ctx, leader, target.permission)
        # Booked before the group got other books: that it was, but not where and as what
        former = target.states(db, None, kind, facts.keys() - found.keys())
        nothing = SourceState(SourceStatus.NONE)
        for each, fact in facts.items():
            state = found.get(each) or former.get(each, nothing)
            shown[each] = replace(
                _shown(state, reader and each in found, leader), missing=_missing(fact)
            )
    return shown if kept else None


def _own_facts(
    db: Session, ctx: GroupContext, source: AccountingSource, source_ids: Collection[uuid.UUID]
) -> list[tuple[uuid.UUID, SourceFacts]]:
    """Loads the sources a group may ask about.

    :param db: Database session.
    :param ctx: Group context of the request.
    :param source: Kind of the sources.
    :param source_ids: Their ids.
    :return: Books and facts of each. Those of another group are left out; for sources of the club
        the groups with the same books count, and the whole account for one that names its books.
    """
    facts = source.load(db, source_ids).values()
    group, books_id = ctx.group, ctx.group.books_id
    groups, account = {group.id}, {group.id}
    if source.of_account:
        books_of = dict(
            db.execute(select(Group.id, Group.books_id).where(Group.account_id == group.account_id))
            .tuples()
            .all()
        )
        account = set(books_of)
        groups |= {key for key, books in books_of.items() if books == books_id}
    return [
        (each.books_id or books_id, each)
        for each in facts
        if each.group_id in (groups if each.books_id is None else account)
    ]


def state_of(db: Session, ctx: GroupContext, kind: str, source_id: uuid.UUID) -> ShownState | None:
    """Tells what became of one source, for its page.

    :param db: Database session.
    :param ctx: Group context of the request.
    :param kind: Kind of the source.
    :param source_id: Its id.
    :return: The state, ``None`` when the page shows no section "Buchhaltung".
    """
    return (states_of(db, ctx, kind, [source_id]) or {}).get(source_id)
