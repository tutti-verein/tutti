# SPDX-License-Identifier: AGPL-3.0-or-later
"""Messages after an action, shown once as a toast on the next page.

Routes answer a form post with a redirect, so the message cannot go into the response body. It
waits in the signed session cookie instead and ``layout/_toasts.html`` takes it out when the next
page renders. Nothing is stored on the server, and a message that is never shown (for example
because the redirect leads to a download) is dropped with the session after 24 hours.

A ``danger`` message may name the form field it belongs to (``field``) and is, by default, the
refusal of a submitted entry (``refused``). ``static/js/modal-retry.js`` reacts only to such
refusals: it opens the modal again with what the user typed and shows the message at its field
(#790). The form values never pass through the server, see "Formulare als Modal" in
``docs/architektur/web-api-und-dateien.md``.
"""

from typing import Literal

from fastapi import Request

SESSION_FLASH_KEY = "flash"
# More than a handful would cover the page, and the cookie has a size limit
MAX_PENDING_MESSAGES = 5

Level = Literal["success", "info", "warning", "danger"]


def flash(
    request: Request,
    message: str,
    level: Level = "success",
    field: str | None = None,
    refused: bool | None = None,
) -> None:
    """Queues a message for the next page the user sees.

    :param request: Current request with session.
    :param message: Text for the user, already translated, plain text (the template escapes it). A
        lazy text is turned into a string here, the session stores JSON.
    :param level: ``success`` for done actions, ``info``, ``warning`` or ``danger`` otherwise.
    :param field: Name of the form field a refusal belongs to (the ``name`` attribute), so a modal
        shows the message there instead of at the top. Only meaningful with ``danger``.
    :param refused: Whether the message is the refusal of a submitted entry; only then does a modal
        open again with the input (``data-nw-refused`` on the toast). ``None`` means yes for
        ``danger`` (every route flashes it for an entry it refused, after a rollback), no otherwise.
        Pass ``False`` for a ``danger`` message that is not about the entry (a failed export, a
        mail that could not be sent), so a modal the user just used does not open for it.
    """
    entry = {"message": str(message), "level": level}
    if field:
        entry["field"] = field
    if refused is None:
        refused = level == "danger"
    if refused and level == "danger":
        entry["refused"] = "1"
    pending = [*request.session.get(SESSION_FLASH_KEY, []), entry]
    request.session[SESSION_FLASH_KEY] = pending[-MAX_PENDING_MESSAGES:]


def take_flashes(request: Request) -> list[dict[str, str]]:
    """Returns the queued messages and clears the queue, so each is shown only once.

    :param request: Current request with session.
    :return: Messages as ``{"message": ..., "level": ...}`` (plus ``"field"`` if the message belongs
        to a form field, ``"refused"`` if it refuses an entry), oldest first, empty if none.
    """
    return request.session.pop(SESSION_FLASH_KEY, [])
