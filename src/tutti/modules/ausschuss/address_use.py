# SPDX-License-Identifier: AGPL-3.0-or-later
"""The part of the committee in the shared address book (#1433, #1435), see ``tutti.address_book``.

Whoever reads the committee reads the address book, whoever writes there maintains it. A letter
copies what it takes (``letters.py``); as long as it is not sent, a change of the entry reaches it,
deleting the entry leaves the copy.
"""

from sqlalchemy import select
from sqlalchemy.orm import Session

from tutti.address_book.kinds import AddressBookUse
from tutti.address_book.service import COPIED
from tutti.models import Address, CommitteeLetter, CommitteeLetterRecipient
from tutti.modules.ausschuss.access import READ, WRITE


def follow_address(db: Session, address: Address) -> None:
    """Hands a changed entry on to the recipients of the letters that are not sent yet.

    :param db: Database session holding the lock of the group; the caller commits.
    :param address: The entry with its new values.
    """
    waiting = db.scalars(
        select(CommitteeLetterRecipient)
        .join(CommitteeLetter, CommitteeLetter.id == CommitteeLetterRecipient.letter_id)
        .where(
            CommitteeLetterRecipient.address_id == address.id,
            CommitteeLetter.sent_on.is_(None),
        )
    )
    for recipient in waiting:
        for name in COPIED:
            setattr(recipient, name, getattr(address, name))
    db.flush()


# Its entry stands next to the letters
ADDRESS_BOOK = AddressBookUse(
    read=READ, write=WRITE, changed=follow_address, nav_after="ausschuss-letters"
)
