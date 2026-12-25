# SPDX-License-Identifier: AGPL-3.0-or-later
"""Mails about expense claims (#699): to the treasurers and back to the member.

* **Treasurers** (``buchhaltung.buchen`` in the leading group) hear once a day that claims wait for
  them, the people with ``buchhaltung.freigeben`` the same of a second approval. Only a new claim
  sets a mail off, it then names how many wait in all, never who handed in what.
* **The member** hears of a question, a rejection and that the money is on its way. The services
  only write down that a mail is due (``AccountingExpenseClaim.notice``), it goes out here.

What is due is claimed with an update and committed *before* the mail goes out, so several
instances send each mail at most once. A failed mail to a member is tried ``MAX_TRIES`` times; one
to the treasurers that reached nobody is due again the next day. Without a relay nothing is sent
and the pages show everything. The updates leave out the change number: nothing the apps show has
changed, and an open form stays valid.

The worker also sends the donation receipts that wait (#700, ``donation_mail.py``).
"""

import logging
import uuid
from collections.abc import Callable, Iterable, Sequence
from contextlib import AbstractContextManager
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import or_, select, update
from sqlalchemy.orm import Session, joinedload

from tutti.background import BackgroundWorker
from tutti.clock import to_local
from tutti.config import Settings
from tutti.i18n import _, ngettext, reset_language, set_language
from tutti.mail import MailError, mail_enabled, send_mail
from tutti.models import (
    AccountingExpenseClaim,
    AccountingSettings,
    ExpenseStatus,
    Group,
    Membership,
    RolePermission,
    User,
)
from tutti.models.base import utc_now
from tutti.models.group import membership_roles
from tutti.modules.buchhaltung.access import APPROVE, EXPENSES, WRITE
from tutti.modules.buchhaltung.clubs import active_clubs
from tutti.modules.buchhaltung.donation_mail import send_receipt_mails
from tutti.modules.buchhaltung.expense_state import NOTICE_REIMBURSED
from tutti.modules.buchhaltung.expenses import (
    NOTICE_QUESTION,
    NOTICE_REJECTED,
    WAITING,
    may_approve_second,
)

logger = logging.getLogger(__name__)

# Seconds between two rounds of the worker; a mail to a member is at most this late
POLL_SECONDS = 600
# Local hour from which the treasurers are written to
TELL_FROM_HOUR = 7
# A mail to a member is tried at most this often, one round apart
MAX_TRIES = 3
# Older news are not worth a mail, e.g. when a club sets up its relay months later
OUTDATED = timedelta(days=7)


@dataclass(frozen=True)
class Letter:
    """One mail.

    :param user: Who gets it, decides the language.
    :param subject: Subject.
    :param lines: Lines of the text.
    """

    user: User
    subject: str
    lines: Sequence[str]


def _holders(db: Session, group: Group, permission: str) -> list[User]:
    """Lists the members of a group with a permission who can be written to.

    :param db: Database session.
    :param group: The leading group.
    :param permission: Key of the permission.
    :return: Members with an address. An app admin counts only with a role that holds it: they
        may do everything everywhere, but do not keep the books of every club.
    """
    holding = (
        select(membership_roles.c.membership_id)
        .join(RolePermission, RolePermission.role_id == membership_roles.c.role_id)
        .where(RolePermission.permission == permission)
    )
    return list(
        db.scalars(
            select(User)
            .join(Membership, Membership.user_id == User.id)
            .where(Membership.group_id == group.id, Membership.id.in_(holding), User.email != "")
            .order_by(User.id)
        )
    )


def _send(settings: Settings, user: User, write: Callable[[], Letter]) -> bool:
    """Writes and sends one mail in the language of its reader.

    :param settings: Settings with the relay.
    :param user: The reader.
    :param write: Builds the mail while the language is set.
    :return: Whether the relay took it; a failure is logged without address and content.
    """
    token = set_language(user.language or settings.default_language)
    try:
        letter = write()
        send_mail(settings, user.email or "", letter.subject, "\n".join(letter.lines) + "\n")
    except Exception as error:  # noqa: BLE001 - one failed mail must not stop the others
        logger.warning(
            "Mail about expense claims to user %s failed: %s",
            user.id,
            error if isinstance(error, MailError) else type(error).__name__,
        )
        return False
    finally:
        reset_language(token)
    return True


def _link(settings: Settings, group: Group, page: str) -> str:
    """Builds the address of a page of the books.

    :param settings: Settings with the base address.
    :param group: The leading group.
    :param page: Last part of the path, starting with a slash.
    :return: The address.
    """
    return f"{settings.base_url.rstrip('/')}/g/{group.slug}/accounting{page}"


# ---- to the treasurers ---------------------------------------------------------------------


def _waiting_letter(
    settings: Settings, group: Group, user: User, count: int, second: bool
) -> Letter:
    """Writes that claims wait for somebody.

    :param settings: Settings with the base address.
    :param group: The leading group.
    :param user: Who decides.
    :param count: How many claims wait for them.
    :param second: Whether it is the second approval they are asked for.
    :return: The mail.
    """
    if second:
        text = ngettext(
            "%(num)s Auslage wartet auf die zweite Freigabe.",
            "%(num)s Auslagen warten auf die zweite Freigabe.",
            count,
        )
    else:
        text = ngettext(
            "%(num)s Auslage wartet auf eine Entscheidung.",
            "%(num)s Auslagen warten auf eine Entscheidung.",
            count,
        )
    return Letter(
        user,
        f"{group.name}: {_('Auslagen prüfen')}",
        [
            text % {"num": count},
            "",
            _("Zu den Auslagen: %(link)s") % {"link": _link(settings, group, "/expenses")},
        ],
    )


def tell_deciders(db: Session, settings: Settings, group: Group, now: datetime) -> int:
    """Writes to who decides about claims, at most once a day and only when there is a new one.

    :param db: Database session; committed before the first mail goes out.
    :param settings: Settings with the relay.
    :param group: The leading group.
    :param now: The moment, timezone-aware.
    :return: Number of mails sent.
    """
    local, claim = to_local(now), AccountingExpenseClaim
    if local.hour < TELL_FROM_HOUR:
        return 0
    waiting = db.scalars(
        select(claim).where(claim.account_id == group.account_id, claim.status.in_(WAITING))
    ).all()
    fresh = {row.id for row in waiting if row.told_at is None}
    if not fresh:
        return 0
    row = AccountingSettings
    taken = db.execute(
        update(row)
        .where(
            row.account_id == group.account_id,
            or_(row.expenses_told_on.is_(None), row.expenses_told_on < local.date()),
        )
        .values(expenses_told_on=local.date())
        .execution_options(synchronize_session=False)
    )
    if taken.rowcount == 0:  # type: ignore[attr-defined]
        # Told today already, or another instance is about to
        db.rollback()
        return 0
    _set_told(db, fresh, now)
    db.commit()
    due: list[tuple[User, int, bool]] = []
    for permission, status in (
        (WRITE, ExpenseStatus.SUBMITTED),
        (APPROVE, ExpenseStatus.SECOND_APPROVAL),
    ):
        second = status == ExpenseStatus.SECOND_APPROVAL
        rows = [each for each in waiting if each.status == status]
        if not any(each.id in fresh for each in rows):
            continue
        for user in _holders(db, group, permission):
            theirs = [each for each in rows if not second or may_approve_second(each, user)]
            if any(each.id in fresh for each in theirs):
                due.append((user, len(theirs), second))
    sent = sum(
        _send(
            settings,
            user,
            lambda user=user, count=count, second=second: _waiting_letter(
                settings, group, user, count, second
            ),
        )
        for user, count, second in due
    )
    if due and not sent:
        # Nobody has heard of them, so they count as new again tomorrow
        _set_told(db, fresh, None)
        db.commit()
    return sent


def _set_told(db: Session, claim_ids: Iterable[uuid.UUID], moment: datetime | None) -> None:
    """Writes down when the people who decide heard of claims.

    :param db: Database session.
    :param claim_ids: The claims.
    :param moment: The moment, ``None`` for not yet.
    """
    db.execute(
        update(AccountingExpenseClaim)
        .where(AccountingExpenseClaim.id.in_(claim_ids))
        .values(told_at=moment)
        .execution_options(synchronize_session=False)
    )


# ---- to the member -------------------------------------------------------------------------


def _member_letter(
    settings: Settings,
    group: Group,
    user: User,
    claim: AccountingExpenseClaim,
    notice: str,
    linked: bool,
) -> Letter:
    """Writes to a member what became of their claim.

    :param settings: Settings with the base address.
    :param group: The leading group.
    :param user: The member.
    :param claim: The claim as it was read.
    :param notice: What there is to say.
    :param linked: Whether the member can open "Meine Auslagen".
    :return: The mail; it holds no bank data.
    """
    values = {"claim": claim.label, "purpose": claim.purpose}
    if notice == NOTICE_QUESTION:
        subject = _("Rückfrage zur Auslage %(claim)s")
        lines = [_("Zur Auslage %(claim)s „%(purpose)s“ gibt es eine Frage:") % values]
        lines += ["", claim.question]
    elif notice == NOTICE_REJECTED:
        subject = _("Auslage %(claim)s abgelehnt")
        lines = [_("Die Auslage %(claim)s „%(purpose)s“ wurde abgelehnt:") % values]
        lines += ["", claim.reason]
    else:
        subject = _("Auslage %(claim)s erstattet")
        lines = [_("Die Auslage %(claim)s „%(purpose)s“ ist erstattet, das Geld ist unterwegs.")]
        lines = [lines[0] % values]
    if linked:
        link = _link(settings, group, f"/my-expenses/{claim.id}")
        lines += ["", _("Zur Auslage: %(link)s") % {"link": link}]
    return Letter(user, f"{group.name}: {subject % values}", lines)


def tell_members(db: Session, settings: Settings, group: Group, now: datetime) -> int:
    """Writes to the members whose claims have news.

    :param db: Database session; committed before every mail.
    :param settings: Settings with the relay.
    :param group: The leading group.
    :param now: The moment, timezone-aware.
    :return: Number of mails sent.
    """
    claim, sent = AccountingExpenseClaim, 0
    rows = db.scalars(
        select(claim)
        .where(claim.account_id == group.account_id, claim.notice != "")
        .options(joinedload(claim.user))
        .order_by(claim.number)
    ).all()
    if not rows:
        return 0
    inside = {user.id for user in _holders(db, group, EXPENSES)}
    known = (NOTICE_QUESTION, NOTICE_REJECTED, NOTICE_REIMBURSED)
    for row in rows:
        notice, tries, status, user = row.notice, row.notice_tries, row.status, row.user
        worth = notice in known and row.updated_at > now - OUTDATED
        same = (claim.id == row.id, claim.status == status, claim.notice_tries == tries)
        taken = db.execute(
            update(claim)
            .where(*same, claim.notice == notice)
            .values(notice="")
            .execution_options(synchronize_session=False)
        )
        db.commit()
        if taken.rowcount == 0 or not worth:  # type: ignore[attr-defined]
            continue
        if user is None or not user.email:
            continue
        if _send(
            settings,
            user,
            lambda user=user, row=row, notice=notice: _member_letter(
                settings, group, user, row, notice, user.id in inside or user.is_admin
            ),
        ):
            sent += 1
        elif tries + 1 < MAX_TRIES:
            # Only when nothing has happened to the claim since
            db.execute(
                update(claim)
                .where(*same, claim.notice == "")
                .values(notice=notice, notice_tries=tries + 1)
                .execution_options(synchronize_session=False)
            )
            db.commit()
    return sent


# ---- worker --------------------------------------------------------------------------------


def send_expense_mails(db: Session, settings: Settings, now: datetime) -> int:
    """Sends everything that is due for all clubs.

    :param db: Database session, committed in between.
    :param settings: Settings with the relay.
    :param now: The moment, timezone-aware.
    :return: Number of mails sent, 0 without a relay.
    """
    if not mail_enabled(settings):
        return 0
    return sum(
        tell_deciders(db, settings, group, now) + tell_members(db, settings, group, now)
        for group in active_clubs(db)
    )


class ExpenseMailWorker(BackgroundWorker):
    """Runs ``send_expense_mails`` and ``send_receipt_mails`` every ``POLL_SECONDS``."""

    name = "expense-mails"

    def __init__(
        self, factory: Callable[[], AbstractContextManager[Session]], settings: Settings
    ) -> None:
        """Prepares the worker; ``start`` begins the loop.

        :param factory: Session factory of the process.
        :param settings: Settings with the relay.
        """
        super().__init__()
        self.factory = factory
        self.settings = settings

    def pause_seconds(self) -> float:
        """Waits ``POLL_SECONDS`` between the rounds.

        :return: Seconds.
        """
        return POLL_SECONDS

    def run_round(self) -> bool:
        """Sends what is due.

        :return: ``False``, the next round comes after the pause.
        """
        with self.factory() as db:
            send_expense_mails(db, self.settings, utc_now())
            send_receipt_mails(db, self.settings, utc_now())
        return False
