# SPDX-License-Identifier: AGPL-3.0-or-later
"""Names and pages of the objects of the books for the change log of the group (#1458)."""

import uuid
from collections.abc import Collection
from dataclasses import replace
from functools import partial

from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload, load_only

from tutti.access import GroupContext
from tutti.history.found import FoundObject, FoundObjects, found_rows, short_name
from tutti.history.kinds import HistoryKind
from tutti.history.people import known_people
from tutti.models import (
    AccountingDocument,
    AccountingDonation,
    AccountingDonor,
    AccountingEntry,
    AccountingExpenseClaim,
    AccountingFiscalYear,
)
from tutti.modules.buchhaltung.access import books_scope


def find_entries(
    db: Session, ctx: GroupContext, kind: HistoryKind, ids: Collection[uuid.UUID]
) -> FoundObjects:
    """Finds entries of the books.

    :param db: Database session.
    :param ctx: Group context.
    :param kind: The kind.
    :param ids: Their ids.
    :return: The entries by id, named by document number and text; a draft may have neither.
    """
    entries = db.scalars(
        select(AccountingEntry)
        .where(AccountingEntry.books_id == books_scope(ctx), AccountingEntry.id.in_(ids))
        .options(
            load_only(AccountingEntry.number, AccountingEntry.text, AccountingEntry.counterparty),
            joinedload(AccountingEntry.fiscal_year).load_only(AccountingFiscalYear.name),
        )
    )
    return {
        entry.id: FoundObject(
            short_name(entry.display_number, entry.text or entry.counterparty),
            f"/accounting/entries/{entry.id}",
        )
        for entry in entries
    }


def find_documents(
    db: Session, ctx: GroupContext, kind: HistoryKind, ids: Collection[uuid.UUID]
) -> FoundObjects:
    """Finds receipts of the books.

    :param db: Database session.
    :param ctx: Group context.
    :param kind: The kind.
    :param ids: Their ids.
    :return: The receipts by id.
    """
    query = select(AccountingDocument.id, AccountingDocument.filename).where(
        AccountingDocument.books_id == books_scope(ctx), AccountingDocument.id.in_(ids)
    )
    return found_rows(db, query, "/accounting/documents/{}")


def find_expenses(
    db: Session, ctx: GroupContext, kind: HistoryKind, ids: Collection[uuid.UUID]
) -> FoundObjects:
    """Finds expense claims of the books, each with the names its history may show.

    :param db: Database session.
    :param ctx: Group context.
    :param kind: The kind.
    :param ids: Their ids.
    :return: The claims by id, named by their number.
    """
    # Here, because the kinds of the module name this file
    from tutti.modules.buchhaltung.history import expense_event

    claims = db.scalars(
        select(AccountingExpenseClaim)
        .where(
            AccountingExpenseClaim.books_id == books_scope(ctx),
            AccountingExpenseClaim.id.in_(ids),
        )
        .options(load_only(AccountingExpenseClaim.number, AccountingExpenseClaim.member_name))
    ).all()
    members = known_people(db, ctx.group.id)
    return {
        claim.id: FoundObject(
            claim.label,
            f"/accounting/expenses/{claim.id}",
            replace(kind, event_text=partial(expense_event, members | {claim.member_name})),
        )
        for claim in claims
    }


def find_donations(
    db: Session, ctx: GroupContext, kind: HistoryKind, ids: Collection[uuid.UUID]
) -> FoundObjects:
    """Finds donations of the books.

    :param db: Database session.
    :param ctx: Group context.
    :param kind: The kind.
    :param ids: Their ids.
    :return: The donations by id, named by the donor.
    """
    query = (
        select(AccountingDonation.id, AccountingDonor.name)
        .join(AccountingDonor, AccountingDonor.id == AccountingDonation.donor_id)
        .where(AccountingDonation.books_id == books_scope(ctx), AccountingDonation.id.in_(ids))
    )
    return found_rows(db, query, "/accounting/donations/{}")
