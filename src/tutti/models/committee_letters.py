# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tables of the letters the committee writes (#1433): letters, their recipients and templates.

They belong to the module Ausschuss like ``committee.py`` and share its prefix ``committee_``, so
every write locks the group first. A letter keeps its recipients as copies: what stood on the
envelope stays, whatever happens to the address book. As long as a letter is not sent, an entry of
the shared address book (``address.py``) passes its changes on to the recipients taken from it
(``address_use.py`` of the module). A sent letter holds its PDF in the file store and never changes
again.

None of them travels with the offline sync of the app, letters are written online.
"""

import uuid
from datetime import date, datetime

from sqlalchemy import BigInteger, CheckConstraint, Date, ForeignKey, Index, Integer, String, Text
from sqlalchemy import text as sql_text
from sqlalchemy.orm import Mapped, mapped_column

from tutti.models.base import Base
from tutti.models.committee import _created_at, _group_id, _updated_at


class CommitteeLetterTemplate(Base):
    """A template of a letter, e.g. "Einladung zum Fest", with placeholders in subject and text."""

    __tablename__ = "committee_letter_templates"
    __table_args__ = (Index("ix_committee_letter_templates_group_id_name", "group_id", "name"),)

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    group_id: Mapped[uuid.UUID] = _group_id()
    name: Mapped[str] = mapped_column(String(200))
    subject: Mapped[str | None] = mapped_column(String(200))
    salutation: Mapped[str | None] = mapped_column(String(200))
    # Markdown
    body: Mapped[str | None] = mapped_column(Text)
    closing: Mapped[str | None] = mapped_column(String(200))
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = _updated_at()


class CommitteeLetter(Base):
    """A letter in the print design of the group, a draft until ``sent_on`` is set."""

    __tablename__ = "committee_letters"
    __table_args__ = (
        Index("ix_committee_letters_group_id_written_on", "group_id", "written_on"),
        Index("ix_committee_letters_link_id", "link_id"),
        CheckConstraint(
            "(link_kind IS NULL) = (link_id IS NULL)", name="link_kind_and_id_together"
        ),
        # A sent letter has its PDF, a draft none
        CheckConstraint(
            "(sent_on IS NULL) = (stored_name IS NULL) AND (sent_on IS NULL) = (sha256 IS NULL)",
            name="sent_with_file",
        ),
        CheckConstraint("size_bytes >= 0", name="size_not_negative"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    group_id: Mapped[uuid.UUID] = _group_id()
    subject: Mapped[str] = mapped_column(String(200))
    # For recipients without one of their own
    salutation: Mapped[str | None] = mapped_column(String(200))
    # Markdown
    body: Mapped[str | None] = mapped_column(Text)
    place: Mapped[str | None] = mapped_column(String(200))
    written_on: Mapped[date] = mapped_column(Date)
    closing: Mapped[str | None] = mapped_column(String(200))
    signer: Mapped[str | None] = mapped_column(String(200))
    signer_role: Mapped[str | None] = mapped_column(String(200))
    # The project the letter belongs to, as kind and id like at an appointment
    link_kind: Mapped[str | None] = mapped_column(String(64))
    link_id: Mapped[uuid.UUID | None] = mapped_column()
    sent_on: Mapped[date | None] = mapped_column(Date)
    # Generated name of the PDF in the file store, its size and checksum
    stored_name: Mapped[str | None] = mapped_column(String(64))
    size_bytes: Mapped[int] = mapped_column(BigInteger, default=0, server_default=sql_text("0"))
    sha256: Mapped[str | None] = mapped_column(String(64))
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = _updated_at()


class CommitteeLetterRecipient(Base):
    """A recipient of a letter; each gets a letter of their own in the same PDF."""

    __tablename__ = "committee_letter_recipients"
    __table_args__ = (
        Index("ix_committee_letter_recipients_letter_id_position", "letter_id", "position"),
        Index("ix_committee_letter_recipients_address_id", "address_id"),
        Index("ix_committee_letter_recipients_group_id", "group_id"),
        CheckConstraint("page_count IS NULL OR page_count >= 1", name="page_count_positive"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    group_id: Mapped[uuid.UUID] = _group_id()
    letter_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("committee_letters.id", ondelete="CASCADE")
    )
    position: Mapped[int] = mapped_column(Integer)
    # The entry of the address book it was taken from, empty for one typed in
    address_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("addresses.id", ondelete="SET NULL")
    )
    name: Mapped[str] = mapped_column(String(200))
    contact_person: Mapped[str | None] = mapped_column(String(200))
    address: Mapped[str | None] = mapped_column(String(500))
    email: Mapped[str | None] = mapped_column(String(254))
    salutation: Mapped[str | None] = mapped_column(String(200))
    # Pages of this recipient in the stored PDF, set when the letter is sent
    page_count: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = _updated_at()
