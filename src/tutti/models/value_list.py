# SPDX-License-Identifier: AGPL-3.0-or-later
"""Lists of values a group maintains in the administration: makers, models, locations, shops (#490).

The fields manufacturer, model, location and shop of inventory items (and the shop of score sets)
are no free text: they are chosen from these lists. One row holds one ordered list. The shop list
is shared by the modules, which is why the table lives in the core and the service
(``tutti.value_lists``) knows no module.
"""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import DateTime, ForeignKey, String, Text, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from tutti.models.base import Base, utc_now


class ValueList(Base):
    """One list of values of a group for one kind and scope."""

    __tablename__ = "value_lists"
    # One list per group, kind and scope; the constraint also serves lookups by group
    __table_args__ = (UniqueConstraint("group_id", "kind", "scope"),)

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    group_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("groups.id", ondelete="CASCADE"))
    # What the list holds: manufacturer, model, location or shop (``value_lists.KINDS``)
    kind: Mapped[str] = mapped_column(String(16))
    # Empty for a list of the whole group (location, shop); the area key for the makers of an
    # area; ``<area>/<lower-case maker>`` for the models of a maker (``value_lists.model_scope``)
    scope: Mapped[str] = mapped_column(Text, default="", server_default="")
    # The values in their order, each once whatever the case
    values: Mapped[list[Any]] = mapped_column(
        JSONB, default=list, server_default=text("'[]'::jsonb")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now
    )
