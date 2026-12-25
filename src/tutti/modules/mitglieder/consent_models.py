# SPDX-License-Identifier: AGPL-3.0-or-later
"""Pydantic models of the consents of a person (#715), shared by the master sheet, the own sheet
and the route that sets them."""

import uuid
from datetime import datetime

from pydantic import Field

from tutti.api.models import OptionalText, RequestModel, ResponseModel
from tutti.models import ConsentKind
from tutti.modules.mitglieder.consents import ConsentRow


class ConsentOut(ResponseModel):
    """One consent of a person."""

    kind: ConsentKind = Field(
        description="`photo_web` (photo on the website), `photo_tutti` (photo in Tutti), "
        "`association` (passing on to the association) or `birthday` (birthday in lists)"
    )
    granted: bool = Field(description="Whether the consent is given now; never set means `false`")
    changed_at: datetime | None = Field(
        description="When it was given or withdrawn last, `null` while it was never set"
    )
    changed_by_id: uuid.UUID | None = Field(
        description="Who set it last (the person or the keeper), `null` while never set"
    )
    changed_by_name: OptionalText = Field(description="Name of that user, `null` without one")


class ConsentChanges(RequestModel):
    """The consents to change; those left out stay as they are."""

    photo_web: bool | None = None
    photo_tutti: bool | None = None
    association: bool | None = None
    birthday: bool | None = None

    def as_changes(self) -> dict[ConsentKind, bool]:
        """Turns the given fields into the changes the service takes.

        :return: New state per consent, only for the fields that were sent and are not ``null``.
        """
        given = self.model_dump(exclude_unset=True)
        return {ConsentKind(name): value for name, value in given.items() if value is not None}


def consents_out(rows: list[ConsentRow]) -> list[ConsentOut]:
    """Builds the answer for the consents of a person.

    :param rows: Rows of ``consents.consent_rows``.
    :return: One entry per consent.
    """
    return [
        ConsentOut(
            kind=row.kind,
            granted=row.granted,
            changed_at=row.changed_at,
            changed_by_id=row.changed_by_id,
            changed_by_name=row.changed_by_name,
        )
        for row in rows
    ]
