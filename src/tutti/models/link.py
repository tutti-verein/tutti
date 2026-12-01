# SPDX-License-Identifier: AGPL-3.0-or-later
"""Short links: a lasting code per object (a score set, an item) for QR codes on printed labels.

The core owns the table, modules announce which objects get a link (``ModuleSpec.link_kinds``).
A label holds for years, so the code does not depend on the slug of the group, on paths of the
interface or on the id of the object; it stays when the account moves (export and import keep it).
The code is no secret and gives no rights, opening it needs the membership like every page.
"""

import uuid
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from tutti.models.base import Base, utc_now


class ObjectLink(Base):
    """The short link of one object; created on first use, at most one per object."""

    __tablename__ = "object_links"
    __table_args__ = (UniqueConstraint("kind", "object_id", name="uq_object_links_object"),)

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    # Upper case letters and digits without look-alikes, see tutti.links.service.ALPHABET
    code: Mapped[str] = mapped_column(String(16), unique=True)
    group_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("groups.id", ondelete="CASCADE"), index=True
    )
    # Kind of the object as a module announces it, "<module>.<object>"
    kind: Mapped[str] = mapped_column(String(64))
    object_id: Mapped[uuid.UUID]
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
