# SPDX-License-Identifier: AGPL-3.0-or-later
"""Messages after an action, shown once as a toast on the next page.

Routes answer a form post with a redirect, so the message cannot go into the response body. It
waits in the signed session cookie instead and ``layout/_toasts.html`` takes it out when the next
page renders. Nothing is stored on the server, and a message that is never shown (for example
because the redirect leads to a download) is dropped with the session after 24 hours.
"""

from typing import Literal

from fastapi import Request

SESSION_FLASH_KEY = "flash"
# More than a handful would cover the page, and the cookie has a size limit
MAX_PENDING_MESSAGES = 5

Level = Literal["success", "info", "warning", "danger"]


def flash(request: Request, message: str, level: Level = "success") -> None:
    """Queues a message for the next page the user sees.

    :param request: Current request with session.
    :param message: Text for the user, already translated, plain text (the template escapes it). A
        lazy text is turned into a string here, the session stores JSON.
    :param level: ``success`` for done actions, ``info``, ``warning`` or ``danger`` otherwise.
    """
    pending = [
        *request.session.get(SESSION_FLASH_KEY, []),
        {"message": str(message), "level": level},
    ]
    request.session[SESSION_FLASH_KEY] = pending[-MAX_PENDING_MESSAGES:]


def take_flashes(request: Request) -> list[dict[str, str]]:
    """Returns the queued messages and clears the queue, so each is shown only once.

    :param request: Current request with session.
    :return: Messages as ``{"message": ..., "level": ...}``, oldest first, empty if none.
    """
    return request.session.pop(SESSION_FLASH_KEY, [])
