# SPDX-License-Identifier: AGPL-3.0-or-later
"""JSON routes for the reminder settings of the committee (#842), ``GET|PUT …/reminder-settings``.

Reading needs the read permission of the module, writing ``ausschuss.vorlagen``. The reminder
itself is a mail to the members responsible for the topics of a meeting (``reminders.py``); it is
off by default and needs the mail relay of the installation.
"""

from fastapi import APIRouter
from pydantic import Field

from tutti.access import ApiGroupAccess
from tutti.api.models import RequestModel
from tutti.db import DbSession
from tutti.modules.ausschuss.access import ApiCommitteeTemplatesAccess
from tutti.modules.ausschuss.api import unprocessable
from tutti.modules.ausschuss.common import CommitteeError
from tutti.modules.ausschuss.reminders import (
    MAX_DAYS,
    MAX_HOUR,
    MIN_DAYS,
    MIN_HOUR,
    ReminderSettings,
    reminder_settings,
    store_reminder_settings,
)

router = APIRouter(prefix="/api/v1/g/{slug}/committee", tags=["committee"])


class CommitteeReminderSettingsBody(RequestModel):
    """Whether and when the responsible members get a reminder before a meeting."""

    enabled: bool = Field(
        False, description="Send the reminder mail (default off; needs the mail relay)"
    )
    days_before: int = Field(
        3,
        ge=MIN_DAYS,
        le=MAX_DAYS,
        description="Days before the day of the meeting the reminder is due (1 to 14)",
    )
    hour: int = Field(
        18,
        ge=MIN_HOUR,
        le=MAX_HOUR,
        description="Local hour of the instance from which the reminder is due (0 to 23)",
    )


@router.get("/reminder-settings")
def get_reminder_settings(ctx: ApiGroupAccess, db: DbSession) -> CommitteeReminderSettingsBody:
    """Reads the reminder settings of the group.

    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :return: The settings; the defaults (off, 3 days, 18 hours) while none were set.
    """
    return CommitteeReminderSettingsBody(**vars(reminder_settings(db, ctx.group)))


@router.put("/reminder-settings")
def put_reminder_settings(
    body: CommitteeReminderSettingsBody, ctx: ApiCommitteeTemplatesAccess, db: DbSession
) -> CommitteeReminderSettingsBody:
    """Sets the reminder settings of the group.

    :param body: The whole settings.
    :param ctx: Group context with `ausschuss.vorlagen`.
    :param db: Database session of the request.
    :return: The settings as stored.
    :raises HTTPException: 422 for days or hour out of range.
    """
    try:
        store_reminder_settings(db, ctx.group, ReminderSettings(**body.model_dump()))
    except CommitteeError as error:
        raise unprocessable(
            error, {"reminder_days_before": "days_before", "reminder_hour": "hour"}
        ) from None
    db.commit()
    return CommitteeReminderSettingsBody(**vars(reminder_settings(db, ctx.group)))
