# SPDX-License-Identifier: AGPL-3.0-or-later
"""Rate limits for login, uploads and the API, counted in the shared state.

Each limit allows ``count`` hits per ``seconds`` for one user or one address. With Valkey
(``VALKEY_URL``) all instances count together, without it every instance counts on its own, which
still stops a single client hammering one instance. ``RATE_LIMITS_ENABLED=false`` switches all
limits off; ``RATE_LIMITS`` changes single limits, e.g. ``login=10/60,api=1200/60``.

The limits are generous on purpose: they stop scripts and mistakes in clients, not people. A
rehearsal where thirty musicians download their folder at once stays far below them: downloads
in the browser are not limited at all, downloads through the API count against ``api`` per user.
"""

import logging
from dataclasses import dataclass

from fastapi import HTTPException, Request, status

from tutti.config import Settings
from tutti.i18n import _l
from tutti.shared_state import SharedState

logger = logging.getLogger(__name__)

# Lazy: the scan page of the inventory shows it too
TOO_MANY = _l("Zu viele Anfragen in kurzer Zeit. Bitte warte einen Moment und versuche es erneut.")


@dataclass(frozen=True)
class Limit:
    """Allowed hits per window.

    :param count: Hits allowed in one window.
    :param seconds: Length of the window.
    """

    count: int
    seconds: int


DEFAULT_LIMITS = {
    # Starting a login, per address (a script flooding the IdP). Generous, because a whole
    # band behind one router shares an address before a rehearsal
    "login": Limit(100, 300),
    # PDF uploads and import uploads, per user
    "upload": Limit(300, 3600),
    # Suggestions while typing in a form field (web and API), per user; a request per keystroke
    "suggest": Limit(600, 60),
    # Requests to /api/v1 with a token, per user
    "api": Limit(1200, 60),
    # Opening short links and their QR codes (web and API) and access links of the card index
    # (#713), per user; against trying codes
    "links": Limit(120, 60),
    # Drawing label PDFs and previews (web and API), per user; each can hold up to 1000 QR codes
    "labels": Limit(30, 60),
    # Drawing loan slips and receipts of returns (web and API, #340, #423), per user; like
    # labels, each is a PDF
    "slips": Limit(30, 60),
    # Drawing tables of contents of setlists (web and API, #408), per user; each is a PDF
    "toc": Limit(30, 60),
    # Drawing schedules of projects as PDF (web, #446), per user; each is a PDF of up to 60 pages
    "timeline": Limit(30, 60),
    # Drawing shift plans as PDF (web, #541), per user; each holds a page or two per day
    "shifts": Limit(30, 60),
    # Downloading the inventory as CSV or Excel (web and API, #205), per user; each holds up to
    # 20,000 items
    "export": Limit(30, 60),
    # Downloading forScore setlists with the PDFs of the parts (web and API, #392), per user; a
    # build holds the parts of a whole setlist in memory, a member needs one or two per gig
    "forscore": Limit(10, 60),
    # Damage and loss reports of members under "Meine Ausrüstung" (web and API, #425), per user
    # and day; each is a repair for the Inventarwart and may carry a photo, a member makes one or
    # two in a season. ``damage.py`` limits them per item on top
    "reports": Limit(10, 86400),
    # Drawing the agenda or the minutes of a committee meeting as PDF (web and API, #599), per
    # user; each is a PDF of a few pages
    "committee_pdf": Limit(30, 60),
    # Sending the agenda or the minutes to the committee by email (web and API, #599), per user;
    # each sending is one mail per person through the relay, a chair sends one or two per meeting
    "committee_mail": Limit(10, 3600),
    # Fetches of the calendar subscription (#604), per feed, and links that do not work, per
    # address. Calendars poll every 5 to 60 minutes, a member may subscribe on a few devices
    "calendar": Limit(120, 3600),
    # Checking the locked books (web and API, #695), per user; each reads every locked entry and on
    # request the files of the receipts of a year. The receipts of an audit as ZIP (#704) count here
    # too, they read the same files
    "books_check": Limit(10, 600),
    # Sign-ins and renewals of assistants through the MCP server (Entra only, #1379), per address.
    # An assistant on the web asks from few addresses for all its users, each about once an hour
    "mcp_token": Limit(300, 300),
}


def parse_limits(text: str) -> dict[str, Limit]:
    """Reads ``RATE_LIMITS`` such as ``login=10/60,api=1200/60`` over the defaults.

    :param text: Comma-separated ``name=count/seconds`` pairs; unknown names and broken pairs
        are logged and ignored.
    :return: The limits in effect.
    """
    limits = dict(DEFAULT_LIMITS)
    for pair in filter(None, (part.strip() for part in text.split(","))):
        name, _sep, value = pair.partition("=")
        count, _sep, seconds = value.partition("/")
        try:
            limit = Limit(int(count), int(seconds))
            if name.strip() not in limits or limit.count < 1 or limit.seconds < 1:
                raise ValueError(pair)
        except ValueError:
            logger.warning("RATE_LIMITS entry ignored: %r", pair)
            continue
        limits[name.strip()] = limit
    return limits


def client_address(request: Request) -> str:
    """Returns the address of the client as the proxy reported it.

    :param request: Current request.
    :return: The address, ``unknown`` when there is none (tests, sockets).
    """
    return request.client.host if request.client else "unknown"


def enforce(request: Request, name: str, subject: str) -> None:
    """Counts a hit and refuses the request when the limit of the window is used up.

    :param request: Current request, its app holds settings and shared state.
    :param name: Name of the limit, a key of ``DEFAULT_LIMITS``.
    :param subject: Whom the limit applies to: a user id or an address.
    :raises HTTPException: 429 with ``Retry-After`` when the limit is exceeded.
    """
    settings: Settings = request.app.state.settings
    if not settings.rate_limits_enabled:
        return
    limit = request.app.state.rate_limits[name]
    shared: SharedState = request.app.state.shared
    hits = shared.hit(f"rate:{name}:{subject}", limit.seconds)
    if hits > limit.count:
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS,
            TOO_MANY,
            headers={"Retry-After": str(limit.seconds)},
        )
