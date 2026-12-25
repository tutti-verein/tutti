# SPDX-License-Identifier: AGPL-3.0-or-later
"""Reads the forms of the pages: a form as a whole and the text of a field for a day.

``SubmittedForm`` is for forms whose fields are only known at runtime (#1082). Reading a request
body needs ``await``. A route that does it itself has to be ``async`` and then runs on the event
loop: every query and every PDF it works on stops all other requests of the instance.
``SubmittedForm`` reads the form in a dependency, so the route is a plain ``def`` and runs in the
thread pool like the others. ``tests/test_async_routes.py`` keeps it that way.

``read_day``, ``read_optional_day`` and ``day_or_none`` turn the text of a date input into a day
(#1092). They only read: which days a field takes is up to the services (``tutti.date_limits``).
"""

from collections.abc import Mapping
from datetime import date
from typing import Annotated

from fastapi import Depends, Request
from starlette.datastructures import FormData


async def read_form(request: Request) -> FormData:
    """Reads the form of a request.

    :param request: Current request.
    :return: The form.
    """
    return await request.form()


SubmittedForm = Annotated[FormData, Depends(read_form)]


def text_fields(form: Mapping[str, object]) -> dict[str, str]:
    """Takes the text fields of a form, without uploads.

    :param form: The form.
    :return: Text by name; the last one counts for a name sent twice.
    """
    return {name: value for name, value in form.items() if isinstance(value, str)}


def read_day(text: str, error: Exception) -> date:
    """Reads the day of a field that must not be empty.

    :param text: What the field sent, ``YYYY-MM-DD``; a caller that takes spaces around it trims.
    :param error: The error of the module, with its message and the name of the field.
    :return: The day.
    :raises Exception: ``error`` for text that is no day, also for an empty one.
    """
    day = day_or_none(text)
    if day is None:
        raise error
    return day


def read_optional_day(text: str, error: Exception) -> date | None:
    """Reads the day of a field that may stay empty; spaces around it do not matter.

    :param text: What the field sent, ``YYYY-MM-DD`` or empty.
    :param error: The error of the module, with its message and the name of the field.
    :return: The day, ``None`` for an empty field.
    :raises Exception: ``error`` for text that is no day.
    """
    return read_day(text.strip(), error) if text.strip() else None


def day_or_none(text: str) -> date | None:
    """Reads a day from the address of a page, which opens whatever it says.

    :param text: ``YYYY-MM-DD``; a caller that takes spaces around it trims.
    :return: The day, ``None`` for an empty text and for one that is no day.
    """
    try:
        return date.fromisoformat(text)
    except ValueError:
        return None


def errors_at(
    error: Exception | str | None, names: Mapping[str, str] | None = None
) -> dict[str, str]:
    """Sorts a refusal under the field it names, for ``templates/_field_error.html`` (#1264).

    :param error: What a service refused, with ``field`` when it names one, a plain message without
        a field, or ``None`` when nothing was refused.
    :param names: Name in the form by the name the service gives a field, where they differ.
    :return: The message by the name of its field, ``form`` for one without a field; empty without
        a message. The page shows a message whose field it does not have on top.
    """
    if error is None or not str(error):
        return {}
    field = getattr(error, "field", None) or ""
    return {(names or {}).get(field, field) or "form": str(error)}
