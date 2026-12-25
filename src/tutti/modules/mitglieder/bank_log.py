# SPDX-License-Identifier: AGPL-3.0-or-later
"""Log of the access to bank data (#724, part 4).

Every time somebody opens the bank data of a person, changes or deletes them, or takes them into
an information file, a row of ``register_bank_access`` says who, which person (by member number)
and when; so does the download of the file of a fee run, for everybody in it. The log holds no bank
value. A look is not written twice for the same user and person
within ``DEDUPE_MINUTES``, so reloading a sheet does not flood it. The log is read on the page
"Zugriffe auf Bankdaten" with ``mitglieder.protokoll`` (the board and the app admin).
"""

import uuid
from collections.abc import Collection
from dataclasses import dataclass
from datetime import timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from tutti.access import GroupContext
from tutti.clock import now
from tutti.models import RegisterBankAccess, RegisterPerson

# Action names as stored
VIEW = "view"
CHANGE = "change"
DELETE = "delete"
INFORMATION = "information"
# The file of a fee run with the IBAN of everybody it debits (#720)
COLLECT = "collect"
# Another look of the same user at the same person inside this time is not written again
DEDUPE_MINUTES = 10
PAGE_SIZE = 50


def record(db: Session, ctx: GroupContext, action: str, person: RegisterPerson) -> None:
    """Writes one entry; the caller commits.

    :param db: Database session.
    :param ctx: Group context of the request, names the user.
    :param action: ``view``, ``change``, ``delete`` or ``information``.
    :param person: The person whose bank data are meant.
    """
    user_id = ctx.user.id
    if action == VIEW:
        cutoff = now() - timedelta(minutes=DEDUPE_MINUTES)
        seen = db.scalar(
            select(func.count())
            .select_from(RegisterBankAccess)
            .where(
                RegisterBankAccess.account_id == person.account_id,
                RegisterBankAccess.person_id == person.id,
                RegisterBankAccess.user_id == user_id,
                RegisterBankAccess.action == VIEW,
                RegisterBankAccess.at >= cutoff,
            )
        )
        if seen:
            return
    db.add(
        RegisterBankAccess(
            account_id=person.account_id,
            person_id=person.id,
            member_number=person.member_number,
            user_id=user_id,
            user_name=ctx.user.display_name,
            action=action,
            at=now(),
        )
    )
    db.flush()


def record_many(
    db: Session, ctx: GroupContext, action: str, people: Collection[RegisterPerson]
) -> None:
    """Writes one entry per person for a file that holds bank data of all of them.

    A second download within ``DEDUPE_MINUTES`` is not written again.

    :param db: Database session; the caller commits.
    :param ctx: Group context of the request, names the user.
    :param action: What was done.
    :param people: The people of one club.
    """
    entry = RegisterBankAccess
    seen = set(
        db.scalars(
            select(entry.person_id).where(
                entry.account_id == ctx.group.account_id,
                entry.user_id == ctx.user.id,
                entry.action == action,
                entry.at >= now() - timedelta(minutes=DEDUPE_MINUTES),
            )
        )
    )
    db.add_all(
        entry(
            account_id=person.account_id,
            person_id=person.id,
            member_number=person.member_number,
            user_id=ctx.user.id,
            user_name=ctx.user.display_name,
            action=action,
            at=now(),
        )
        for person in people
        if person.id not in seen
    )
    db.flush()


@dataclass(frozen=True)
class LogPage:
    """One page of the log.

    :param rows: The entries, newest first.
    :param page: Number of the page, from 1.
    :param pages: Number of pages.
    :param total: Number of entries.
    """

    rows: list[RegisterBankAccess]
    page: int
    pages: int
    total: int


def list_log(
    db: Session, account_id: uuid.UUID, page: int = 1, page_size: int = PAGE_SIZE
) -> LogPage:
    """Reads a page of the log of a club.

    :param db: Database session.
    :param account_id: The club.
    :param page: Page number from 1; one out of range is moved into it.
    :param page_size: Entries per page.
    :return: The page.
    """
    total = (
        db.scalar(
            select(func.count())
            .select_from(RegisterBankAccess)
            .where(RegisterBankAccess.account_id == account_id)
        )
        or 0
    )
    pages = max(1, -(-total // page_size))
    page = min(max(page, 1), pages)
    rows = db.scalars(
        select(RegisterBankAccess)
        .where(RegisterBankAccess.account_id == account_id)
        .order_by(RegisterBankAccess.at.desc(), RegisterBankAccess.id)
        .limit(page_size)
        .offset((page - 1) * page_size)
    ).all()
    return LogPage(list(rows), page, pages, total)
