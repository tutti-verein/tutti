# SPDX-License-Identifier: AGPL-3.0-or-later
"""Web addresses that users enter, such as the publisher's page or a recording of a piece (#530).

Such links end up as ``href`` in pages, print views and API answers, so only absolute ``http`` and
``https`` addresses with a host are accepted: ``javascript:``, ``data:`` and relative paths could
otherwise run code or lead into the app. Form, API and MCP tools use the same check.
"""

from urllib.parse import urlsplit

from tutti.i18n import N_, _

# Longest address that is stored; real shop and video links stay far below it
MAX_URL_LENGTH = 2000

INVALID_URL = N_("Bitte eine vollständige Webadresse mit http:// oder https:// angeben.")
URL_TOO_LONG = N_("Die Webadresse darf höchstens {max} Zeichen lang sein.")


class InvalidUrlError(ValueError):
    """The text is no usable web address; the message can be shown to the user.

    ``field`` names the field it was entered in, once the caller has said which.
    """

    field: str | None = None


def clean_url(value: str | None) -> str | None:
    """Checks a web address and returns it in its stored form.

    :param value: The text as entered; empty or ``None`` means no address.
    :return: The trimmed address, ``None`` for empty input.
    :raises InvalidUrlError: When it is not an absolute ``http``/``https`` address with a host,
        contains spaces or control characters, or is longer than ``MAX_URL_LENGTH``.
    """
    text = (value or "").strip()
    if not text:
        return None
    if len(text) > MAX_URL_LENGTH:
        raise InvalidUrlError(_(URL_TOO_LONG).format(max=MAX_URL_LENGTH))
    if any(char.isspace() or ord(char) < 32 or ord(char) == 127 for char in text):
        raise InvalidUrlError(_(INVALID_URL))
    try:
        parts = urlsplit(text)
        host = parts.hostname
    except ValueError as error:  # e.g. a broken IPv6 host or port
        raise InvalidUrlError(_(INVALID_URL)) from error
    if parts.scheme.lower() not in ("http", "https") or not host:
        raise InvalidUrlError(_(INVALID_URL))
    return text


def display_url(url: str | None) -> str:
    """Shortens an address for reading: without scheme, ``www.`` and a trailing slash.

    :param url: A stored address, or ``None``.
    :return: E.g. ``video.example/watch?v=abc`` for ``https://www.video.example/watch?v=abc``, empty
        for ``None``.
    """
    if not url:
        return ""
    rest = url.split("://", 1)[-1]
    if rest.lower().startswith("www."):
        rest = rest[4:]
    return rest.rstrip("/")


def safe_url(value: object) -> str | None:
    """Returns a stored or imported address only when it still passes ``clean_url``.

    For data that did not come through a form or the API, such as the snapshot of a played
    setlist from an account import: a broken address is dropped instead of failing the page.

    :param value: The value as read, of any type.
    :return: The checked address, ``None`` for anything that is no web address.
    """
    if not isinstance(value, str):
        return None
    try:
        return clean_url(value)
    except InvalidUrlError:
        return None
