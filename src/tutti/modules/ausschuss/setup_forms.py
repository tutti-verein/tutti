# SPDX-License-Identifier: AGPL-3.0-or-later
"""Helpers shared by the setup pages of the committee (#593): reading forms, moving, errors.

The pages (``rubric_routes``, ``template_routes``, ``seat_routes``) open their forms as modals
(#760). A refused entry is answered with a red toast that names its field and a redirect to the page
the user came from. ``static/js/modal-retry.js`` opens the form again there, with what was typed and
the message at the field (#790, #1264).
"""

import uuid
from collections.abc import Mapping, Sequence
from datetime import date, time

from fastapi import Request
from fastapi.responses import RedirectResponse

from tutti.access import GroupContext
from tutti.flash import flash_refusal
from tutti.forms import read_optional_day
from tutti.groups.routes import redirect_to
from tutti.i18n import _
from tutti.modules.ausschuss.common import CommitteeError


def committee_path(ctx: GroupContext, tail: str = "") -> str:
    """Builds a path below the committee pages of the group.

    :param ctx: Group context.
    :param tail: Path behind ``/committee``, starting with a slash.
    :return: ``/g/<slug>/committee<tail>``.
    """
    return f"/g/{ctx.group.slug}/committee{tail}"


def parse_uuid(value: str, field: str, message: str) -> uuid.UUID | None:
    """Reads an id from a selection.

    :param value: Text of the selection, empty for none.
    :param field: Form field for the error.
    :param message: German message for a text that is no id.
    :return: The id, ``None`` when empty.
    :raises CommitteeError: for a text that is no id.
    """
    if not value.strip():
        return None
    try:
        return uuid.UUID(value.strip())
    except ValueError:
        raise CommitteeError(message, field) from None


def parse_time(value: str, field: str) -> time | None:
    """Reads a time of day from a time input.

    :param value: ``HH:MM`` or empty.
    :param field: Form field for the error.
    :return: The time, ``None`` when empty.
    :raises CommitteeError: for a text that is no time.
    """
    text = value.strip()
    if not text:
        return None
    try:
        return time.fromisoformat(text)
    except ValueError:
        raise CommitteeError(_("Bitte eine gültige Uhrzeit eingeben."), field) from None


def parse_date(value: str, field: str) -> date | None:
    """Reads a day from a date input.

    :param value: ``YYYY-MM-DD`` or empty.
    :param field: Form field for the error.
    :return: The day, ``None`` when empty.
    :raises CommitteeError: for a text that is no date.
    """
    return read_optional_day(value, CommitteeError(_("Bitte ein gültiges Datum eingeben."), field))


def moved[T](ids: Sequence[T], target: T, direction: str) -> list[T]:
    """Moves one entry of a list one place up or down.

    :param ids: Ids in their current order.
    :param target: The entry to move.
    :param direction: ``up`` or ``down``.
    :return: The new order; unchanged at the ends of the list or for an unknown direction.
    """
    order = list(ids)
    if target not in order or direction not in ("up", "down"):
        return order
    index = order.index(target)
    other = index - 1 if direction == "up" else index + 1
    if 0 <= other < len(order):
        order[index], order[other] = order[other], order[index]
    return order


def refuse(
    request: Request,
    error: CommitteeError,
    target: str,
    names: Mapping[str, str] | None = None,
    *,
    keep_text: bool = False,
) -> RedirectResponse:
    """Answers an entry the services refused: a red toast and back to the page.

    The field of the error goes with the toast, so a modal opens again with the message at the
    field (#790). One that showed an older state stays closed, see ``flash_refusal``.

    :param request: Current request, the message is queued in its session.
    :param error: What the service refused.
    :param target: Path of the page to return to.
    :param names: Name in the form by the name the service gives a field, where they differ.
    :param keep_text: Whether the dialog holds a text that must not be lost then.
    :return: Redirect with 303.
    """
    field = (names or {}).get(error.field, error.field)
    flash_refusal(request, error, field, keep_text=keep_text)
    return redirect_to(target)


def parse_membership_ids(values: list[str]) -> list[uuid.UUID]:
    """Reads the members ticked in a form, for the responsibles of a rubric or topic (#842).

    :param values: The repeated form field ``membership_id``; empty entries are ignored.
    :return: The ids in the order sent.
    :raises CommitteeError: for a text that is no id.
    """
    ids = []
    for value in values:
        member_id = parse_uuid(value, "membership_id", _("Dieses Mitglied gibt es nicht."))
        if member_id is not None:
            ids.append(member_id)
    return ids
