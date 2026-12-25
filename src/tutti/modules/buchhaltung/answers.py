# SPDX-License-Identifier: AGPL-3.0-or-later
"""How pages and API answer a change of the books (#693); ``reading.py`` reads the forms.

Both sides call the same service and only differ in the answer: the API raises an ``ApiError``,
a page shows a toast and goes back, where ``modal-retry.js`` opens the dialog again. Either way a
refused change is rolled back and an accepted one is committed here, so no route forgets it.
"""

from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from typing import Annotated

from fastapi import Request, status
from fastapi.responses import RedirectResponse
from pydantic import Field
from sqlalchemy.orm import Session

from tutti.api.errors import refusal
from tutti.data_crypto import DataLockedError
from tutti.flash import flash, flash_refusal
from tutti.groups.routes import not_found, redirect_to
from tutti.i18n import _
from tutti.modules.buchhaltung.errors import AccountingError


def locked_error() -> AccountingError:
    """Builds the refusal for an IBAN while the server has no key.

    :return: The error, status 409.
    """
    return AccountingError(
        _(
            "Auf dem Server fehlt der Schlüssel DATA_ENCRYPTION_KEY, die IBAN wurde nicht "
            "gespeichert."
        ),
        409,
        "iban",
        api_code="data_locked",
    )


# Of actions that make many rows at once
DryRun = Annotated[
    bool, Field(description="Only tell what would be created and keep nothing (default `false`)")
]


@contextmanager
def api_change(
    db: Session, *, dry_run: bool = False, names: Mapping[str, str] | None = None
) -> Iterator[None]:
    """Commits what the block changes and turns a refusal into an answer of the API.

    :param db: Database session of the request.
    :param dry_run: Whether everything is taken back at the end (#707). Then the block also builds
        the answer, afterwards what it made is gone.
    :param names: Name in the request by the name the service gives a field, where they differ.
    :raises HTTPException: 404, 409 or 422 with the message of the service.
    """
    try:
        yield
    except (AccountingError, DataLockedError) as caught:
        db.rollback()
        error = caught if isinstance(caught, AccountingError) else locked_error()
        error.field = (names or {}).get(error.field, error.field)
        raise refusal(error.status, error) from caught
    if dry_run:
        db.rollback()
    else:
        db.commit()


def page_change(
    request: Request,
    db: Session,
    target: str,
    change: Callable[[], object],
    message: str | Callable[[], str] | None = None,
    names: Mapping[str, str] | None = None,
    *,
    keep_text: bool = False,
) -> RedirectResponse:
    """Runs a change a form asks for and goes back to its page.

    A dialog of an older state stays closed, see ``flash_refusal``.

    :param request: Current request, takes the toast.
    :param db: Database session of the request.
    :param target: Path of the page.
    :param change: The change.
    :param message: Toast after it worked, or what builds it from what the change did;
        "Gespeichert." without one.
    :param names: Input of the form by the name the service gives a field, where they differ.
    :param keep_text: For a dialog with a text somebody wrote: it opens again even then, so the text
        is not lost, and the message says how to go on. Its version stays the old one.
    :return: Redirect with 303.
    :raises HTTPException: 404 for an object of another club.
    """
    try:
        change()
    except (AccountingError, DataLockedError) as caught:
        db.rollback()
        error = caught if isinstance(caught, AccountingError) else locked_error()
        if error.status == status.HTTP_404_NOT_FOUND:
            raise not_found() from caught
        field = (names or {}).get(error.field, error.field)
        flash_refusal(request, error, field, keep_text=keep_text)
        return redirect_to(target)
    db.commit()
    flash(request, message() if callable(message) else message or _("Gespeichert."))
    return redirect_to(target)
