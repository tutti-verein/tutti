# SPDX-License-Identifier: AGPL-3.0-or-later
"""Sends donation receipts to the donors (#700).

Only receipts that are valid without a signature by hand get into the queue
(``donation_receipts.queue_mail``). The worker of the expense mails runs this in the same rounds
(``expense_mail.py``). Each receipt is locked while it is sent, so two workers never send the same
one, and committed on its own. After ``MAX_TRIES`` the treasurer sees that it failed. Addresses and
names never go to the log.
"""

import logging
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from tutti.config import Settings
from tutti.i18n import _, reset_language, set_language
from tutti.mail import MailAttachment, MailError, mail_enabled, send_mail
from tutti.models import (
    AccountingDonationReceipt,
    AccountingDonationSettings,
    Group,
    ReceiptMail,
    User,
)
from tutti.modules.buchhaltung import donation_receipts, donations
from tutti.modules.buchhaltung.books import report_name
from tutti.modules.buchhaltung.clubs import active_clubs
from tutti.modules.buchhaltung.errors import AccountingError
from tutti.modules.buchhaltung.setup import lock_books

logger = logging.getLogger(__name__)

# A mail is tried at most this often, one round of the worker apart
MAX_TRIES = 3


def _language(db: Session, settings: Settings, receipt: AccountingDonationReceipt) -> str:
    """Chooses the language of the mail; the receipt itself is always German.

    :param db: Database session.
    :param settings: Settings with the default language.
    :param receipt: The receipt.
    :return: The language of the donor when they use Tutti, else the default.
    """
    user = db.get(User, receipt.donor.user_id) if receipt.donor.user_id else None
    return (user.language if user else None) or settings.default_language


def _send(db: Session, settings: Settings, receipt: AccountingDonationReceipt, club: str) -> bool:
    """Sends one receipt.

    :param db: Database session.
    :param settings: Settings with relay and file store.
    :param receipt: The receipt.
    :param club: Name of the club.
    :return: Whether the relay took it.
    """
    token = set_language(_language(db, settings, receipt))
    try:
        content = donation_receipts.read_pdf(settings, receipt)
        lines = [
            _("Guten Tag %(name)s,") % {"name": receipt.donor_name},
            "",
            _(
                "vielen Dank für deine Unterstützung. Im Anhang ist die Zuwendungsbestätigung "
                "für %(year)s."
            )
            % {"year": receipt.year},
            _("Bitte hebe sie auf. Das Finanzamt kann sie verlangen."),
            "",
            club,
        ]
        send_mail(
            settings,
            receipt.mail_to,
            _("Zuwendungsbestätigung %(receipt)s von %(club)s")
            % {"receipt": receipt.label, "club": club},
            "\n".join(lines) + "\n",
            [MailAttachment(donation_receipts.filename(receipt), content)],
        )
    except Exception as error:  # noqa: BLE001 - one failed mail must not stop the others
        logger.warning(
            "Mail with donation receipt %s failed: %s",
            receipt.id,
            error if isinstance(error, MailError | AccountingError) else type(error).__name__,
        )
        return False
    finally:
        reset_language(token)
    return True


def _next(db: Session, group: Group, before: datetime) -> AccountingDonationReceipt | None:
    """Locks the next receipt that waits.

    :param db: Database session.
    :param group: Leading group.
    :param before: Begin of the round; what was tried in it waits for the next one.
    :return: The receipt, ``None`` when nothing is left.
    """
    receipt = AccountingDonationReceipt
    return db.scalar(
        select(receipt)
        .where(
            receipt.books_id == group.books_id,
            receipt.mail_state == ReceiptMail.QUEUED,
            receipt.cancelled_at.is_(None),
            (receipt.mail_tries == 0) | (receipt.updated_at < before),
        )
        .order_by(receipt.year, receipt.number)
        .limit(1)
        .with_for_update(skip_locked=True, of=receipt)
        .execution_options(populate_existing=True)
    )


def send_receipt_mails(db: Session, settings: Settings, now: datetime) -> int:
    """Sends every receipt that waits, for all clubs.

    :param db: Database session, committed after every mail.
    :param settings: Settings with the relay.
    :param now: Begin of the round, timezone-aware.
    :return: Number of mails sent, 0 without a relay.
    """
    if not mail_enabled(settings):
        return 0
    sent = 0
    for group in active_clubs(db):
        row = db.get(AccountingDonationSettings, group.books_id)
        club = row.club_name if row and row.club_name else report_name(group)
        while (receipt := _next(db, group, now)) is not None:
            done = _send(db, settings, receipt, club)
            # Not before the mail is out, and after the receipt, see ``_lock_receipt``
            lock_books(db, group.books_id)
            receipt.mail_tries += 1
            # Also when the row changed nothing else, ``_next`` must not find it again
            receipt.updated_at = now
            if done:
                receipt.mail_state, receipt.mailed_at = ReceiptMail.SENT, now
                sent += 1
            elif receipt.mail_tries >= MAX_TRIES:
                receipt.mail_state = ReceiptMail.FAILED
            if receipt.mail_state != ReceiptMail.QUEUED:
                event = "receipt_mailed" if done else "receipt_mail_failed"
                for donation in receipt.donations:
                    donations.record(db, group, donation, event, {"part": receipt.label})
            db.commit()
        db.commit()
    return sent
