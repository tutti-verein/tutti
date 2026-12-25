# SPDX-License-Identifier: AGPL-3.0-or-later
"""Codes of refused changes that an app acts on (#1111).

The services raise their own errors with a text for the user. Where an app has to tell one refusal
from another, the error also carries ``api_code``; ``api/errors.py`` puts it into the answer. Pages
show the text only. The codes are part of the API: ``docs/api/README.md`` lists them.
"""

# The object or the club stands in the way, not the request: the API answers these with 409
CONFLICT_CODES = frozenset(
    {
        "already_done",
        "already_exists",
        "already_lent",
        "archived",
        "client_id_taken",
        "closed",
        "collection_ahead",
        "collection_due",
        "conflict",
        "creditor_id_changed",
        "data_locked",
        "failed",
        "file_damaged",
        "managed",
        "in_use",
        "last_owner",
        "limit_reached",
        "mail_not_configured",
        "nothing_open",
        "nothing_to_download",
        "open_loans",
        "possible_duplicate",
        "quota_exceeded",
        "reserved",
        "running",
        "terms_changed",
        "too_many_reports",
        "version_conflict",
    }
)


def coded[E: Exception](error: E, api_code: str) -> E:
    """Gives an error its code where it is raised.

    :param error: The error of a service.
    :param api_code: The code, one of ``CONFLICT_CODES`` for a conflict.
    :return: The same error, to raise.
    """
    error.api_code = api_code  # type: ignore[attr-defined]
    return error


def is_outdated(error: Exception) -> bool:
    """Tells whether a change was refused because it was made on an older state.

    :param error: The error of a service.
    :return: ``True`` when somebody else changed the object since the page was loaded.
    """
    return getattr(error, "api_code", None) == "version_conflict"


def passed_on[E: Exception](error: E, cause: Exception) -> E:
    """Keeps the code of a refusal that one module reports with the error of another.

    :param error: The error to raise.
    :param cause: The error it stands for.
    :return: ``error``, with the code of ``cause`` when that has one.
    """
    api_code = getattr(cause, "api_code", None)
    return coded(error, api_code) if api_code else error
