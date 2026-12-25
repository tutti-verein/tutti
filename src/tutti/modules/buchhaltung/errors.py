# SPDX-License-Identifier: AGPL-3.0-or-later
"""Errors of the bookkeeping services (#692); pages and API show the text as it is."""

from tutti.i18n import _


class AccountingError(ValueError):
    """A change was refused; ``str()`` is the message for the user.

    :ivar status: HTTP status of the API answer, 422 for bad input, 409 for a state that does not
        allow the change, 404 without a message for an object of another club.
    :ivar field: Name of the form field the message is about, empty for none.
    :ivar api_code: Code an app acts on (``api/errors.py``), empty for the one of the status.
    """

    api_code = ""

    def __init__(
        self, message: str, status: int = 422, field: str = "", *, api_code: str = ""
    ) -> None:
        """Stores message, status, field and code.

        :param message: Text for the user, already translated.
        :param status: HTTP status for the API.
        :param field: Form field.
        :param api_code: Code for an app.
        """
        super().__init__(message)
        self.status = status
        self.field = field
        if api_code:
            self.api_code = api_code


def field_error(message: str, field: str) -> AccountingError:
    """Builds the refusal of a wrong input that names its field.

    :param message: Text for the user, already translated.
    :param field: Form field.
    :return: The error, 422.
    """
    return AccountingError(message, field=field)


class UnknownObjectError(AccountingError):
    """The object does not exist in the books of the club; pages and API answer 404."""

    def __init__(self) -> None:
        """Builds an error without a message."""
        super().__init__("", 404)


class EntryConflictError(AccountingError):
    """Somebody else changed the entry since it was opened."""

    def __init__(self) -> None:
        """Builds the message, always with status 409."""
        super().__init__(
            _("Die Buchung wurde inzwischen geändert. Bitte sieh sie dir noch einmal an."),
            409,
            api_code="version_conflict",
        )
