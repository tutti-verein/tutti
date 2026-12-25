# SPDX-License-Identifier: AGPL-3.0-or-later
"""Search over entries, receipts and donations of all years (#705).

Asks the lists of the three with their own search field, so a hit is found here exactly when the
full list finds it. Amounts are read by ``amount_search.py``. Everything filters by the account the
books belong to.
"""

import uuid
from dataclasses import dataclass

from sqlalchemy.orm import Session

from tutti.modules.buchhaltung import documents, donations, journal
from tutti.modules.buchhaltung.amount_search import AmountSpan, read_span

# Hits of each kind on the page; the full list is one link away
HITS = 10


@dataclass(frozen=True)
class Found:
    """What a search found, the newest first.

    :param entries: Entries of all years with their number.
    :param documents: Receipts.
    :param donations: Donations.
    :param span: The amounts that were looked for, ``None`` when the text is no amount.
    """

    entries: journal.EntryPage
    documents: documents.DocumentPage
    donations: donations.DonationPage
    span: AmountSpan | None

    @property
    def total(self) -> int:
        """Adds up the hits.

        :return: Their number, also of those that are not listed.
        """
        return self.entries.total + self.documents.total + self.donations.total


def find(db: Session, account_id: uuid.UUID, text: str, hits: int = HITS) -> Found | None:
    """Looks for a text, a number or an amount.

    :param db: Database session.
    :param account_id: The account.
    :param text: What was typed.
    :param hits: How many of each kind to load.
    :return: What was found, ``None`` for an empty text.
    """
    text = text.strip()
    if not text:
        return None
    wanted = journal.EntryFilter(text=text)
    return Found(
        journal.list_entries(db, account_id, wanted, page_size=hits),
        documents.list_documents(db, account_id, text=text, page_size=hits),
        donations.list_donations(db, account_id, text=text, page_size=hits),
        read_span(text),
    )
