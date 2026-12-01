# SPDX-License-Identifier: AGPL-3.0-or-later
"""Turns a refused quota check into the answer of the web pages and of the API.

Both answer ``409``. The web shows the German message; the API puts a machine-readable code in
``detail`` (``quota_exceeded``) next to the counter, its limit and its value, so apps can tell a
full account from other conflicts.
"""

from fastapi import HTTPException, status

from tutti.quotas.usage import QuotaExceededError

API_CODE = "quota_exceeded"


def web_error(error: QuotaExceededError) -> HTTPException:
    """Builds the answer of a page for a full counter.

    :param error: The refusal.
    :return: Exception to raise, its detail is the German message.
    """
    return HTTPException(status.HTTP_409_CONFLICT, error.message)


def api_error(error: QuotaExceededError) -> HTTPException:
    """Builds the answer of the API for a full counter.

    :param error: The refusal.
    :return: Exception to raise, its detail carries ``code``, ``metric``, ``limit``, ``used`` and
        ``message``.
    """
    return HTTPException(
        status.HTTP_409_CONFLICT,
        {
            "code": API_CODE,
            "metric": error.metric.value,
            "limit": error.limit,
            "used": error.used,
            "message": error.message,
        },
    )
