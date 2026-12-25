# SPDX-License-Identifier: AGPL-3.0-or-later
"""The one shape of an offline sync below ``/api/v1`` (#1111).

Every module that an app keeps offline has a route ``…/sync``. Its answer starts with the fields of
``SyncPageOut``, next to them stand the changed objects by kind. What is gone comes in ``deleted``
with kind and id, also where a sync knows a single kind, so that an app needs the code once.
"""

import uuid
from typing import Annotated

from fastapi import Query, status
from pydantic import Field

from tutti.api.errors import ApiError
from tutti.api.models import ResponseModel
from tutti.api.versions import SeenText
from tutti.i18n import _

# Code in the error body that tells the app to start a full sync
CURSOR_EXPIRED = "cursor_expired"
# Query parameter of every sync; a cursor nobody handed out answers 410, however long it is
Since = Annotated[SeenText | None, Query(description="Cursor of the previous answer")]


class DeletedOut(ResponseModel):
    """An object that is gone: deleted, moved away or no longer meant for the caller."""

    kind: str = Field(description="Kind of the object, e.g. `setlist`, as `…/sync` describes")
    id: uuid.UUID


class SyncPageOut(ResponseModel):
    """What every page of a sync carries."""

    cursor: str = Field(description="Opaque cursor for the next call, store it after applying")
    has_more: bool = Field(description="Another page follows, call again with `cursor` at once")
    full: bool = Field(
        description="This answer belongs to a full sync: after the last page drop every object "
        "the full sync did not list"
    )
    deleted: list[DeletedOut] = Field(description="Gone since the cursor")


def cursor_expired() -> ApiError:
    """Refuses a cursor that is too old, damaged or from another group.

    :return: The exception to raise, 410 with code ``cursor_expired``.
    """
    return ApiError(
        status.HTTP_410_GONE,
        CURSOR_EXPIRED,
        _("Der Stand ist zu alt. Bitte alles neu abgleichen."),
    )
