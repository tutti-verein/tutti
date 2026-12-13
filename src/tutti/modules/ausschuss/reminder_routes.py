# SPDX-License-Identifier: AGPL-3.0-or-later
"""The page route that saves the reminder settings of the committee (#842).

The settings form sits on the page of the offices next to the other settings of the committee. It
posts here; only ``ausschuss.vorlagen`` (the board) may change the settings, everybody else gets
403 and a foreign group 404, like for the signing settings. The mails themselves are sent by
``reminders.py``.
"""

from typing import Annotated

from fastapi import APIRouter, Form, Request
from fastapi.responses import RedirectResponse
from pydantic import BaseModel

from tutti.db import DbSession
from tutti.flash import flash
from tutti.groups.routes import redirect_to
from tutti.i18n import _
from tutti.modules.ausschuss.access import CommitteeTemplatesAccess
from tutti.modules.ausschuss.common import CommitteeError
from tutti.modules.ausschuss.office_views import parse_int
from tutti.modules.ausschuss.reminders import ReminderSettings, store_reminder_settings
from tutti.modules.ausschuss.setup_forms import committee_path, refuse

router = APIRouter(prefix="/g/{slug}/committee", tags=["committee"])


class ReminderSettingsForm(BaseModel):
    """The reminder settings as text; a checkbox that is not ticked is not sent."""

    reminders_enabled: bool = False
    reminder_days_before: str = "3"
    reminder_hour: str = "18"


@router.post("/reminder-settings", response_model=None)
def save_reminder_settings(
    request: Request,
    ctx: CommitteeTemplatesAccess,
    db: DbSession,
    form: Annotated[ReminderSettingsForm, Form()],
) -> RedirectResponse:
    """Saves whether and when the responsibles of topics get a reminder before a meeting.

    :param request: Current request.
    :param ctx: Group context with ``ausschuss.vorlagen``.
    :param db: Database session of the request.
    :param form: The checkbox, the days and the hour.
    :return: Redirect to the page of the offices, with a toast; a red toast for a value out of
        range.
    """
    target = committee_path(ctx, "/offices")
    try:
        store_reminder_settings(
            db,
            ctx.group,
            ReminderSettings(
                form.reminders_enabled,
                parse_int(
                    form.reminder_days_before,
                    "reminder_days_before",
                    _("Die Zahl der Tage fehlt."),
                ),
                parse_int(form.reminder_hour, "reminder_hour", _("Die Uhrzeit fehlt.")),
            ),
        )
    except CommitteeError as error:
        db.rollback()
        return refuse(request, error, target)
    db.commit()
    flash(request, _("Einstellungen gespeichert."))
    return redirect_to(f"{target}#reminders-heading")
