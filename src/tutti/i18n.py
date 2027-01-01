# SPDX-License-Identifier: AGPL-3.0-or-later
"""Languages of the interface and the API: German and English (#559).

German is the source language: texts in code and templates stay German and are the message ids
of gettext. English lives in ``locale/en/*.po``, one file per area of the app, so several
changes can add texts at the same time without touching the same file. The files are read once
at start; there is no build step and no ``.mo`` file in the repository.

Which language a request gets, in this order:

1. the language chosen in the user menu: at the user once logged in (#922, so it holds on every
   device; ``use_user_language`` applies it as soon as the user is loaded), else the cookie
   ``LANGUAGE_COOKIE`` (login page, share links),
2. the browser's ``Accept-Language``, if it names a supported language,
3. ``DEFAULT_LANGUAGE`` of the installation (German unless set).

``LanguageMiddleware`` decides once per request and keeps the result in a context variable; it
runs before the user is loaded, so ``use_user_language`` corrects the language of web pages
afterwards. The API never reads the choice at the user: apps name their language in
``Accept-Language``.
Code then translates with ``gettext`` (alias ``_``) and ``ngettext``; Jinja gets the same
functions through the i18n extension (``{{ _("…") }}``, ``{% trans %}``). Texts defined at import
time (labels in dictionaries, module descriptions) use ``lazy_gettext`` (alias ``_l``), which
translates when the text is shown. ``N_`` only marks a text for extraction; whoever shows it
calls ``gettext`` on it.

``tests/test_i18n.py`` extracts every marked text and fails when English lacks one.
"""

from collections.abc import Callable, Iterable
from contextvars import ContextVar
from datetime import date, datetime
from decimal import Decimal
from functools import lru_cache
from io import BytesIO
from pathlib import Path
from typing import Literal

from babel import Locale
from babel.dates import format_date as babel_format_date
from babel.dates import format_skeleton as babel_format_skeleton
from babel.dates import format_time as babel_format_time
from babel.messages.catalog import Catalog
from babel.messages.mofile import write_mo
from babel.messages.pofile import read_po
from babel.numbers import format_currency as babel_format_currency
from babel.numbers import format_decimal as babel_format_decimal
from babel.support import LazyProxy, NullTranslations, Translations
from starlette.datastructures import Headers, MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

Language = Literal["de", "en"]
SUPPORTED: tuple[Language, ...] = ("de", "en")
SOURCE_LANGUAGE: Language = "de"
# Name of each language in itself, for the choice in the user menu
LANGUAGE_NAMES: dict[str, str] = {"de": "Deutsch", "en": "English"}
# Cookie of the language chosen in the user menu; absent means "follow the browser"
LANGUAGE_COOKIE = "tutti_language"
# One year, like the color mode: a preference, not a secret
LANGUAGE_MAX_AGE_SECONDS = 365 * 24 * 60 * 60
LOCALE_DIR = Path(__file__).parent / "locale"

_current: ContextVar[Language] = ContextVar("tutti_language", default=SOURCE_LANGUAGE)


def read_catalogs(language: str, directory: Path = LOCALE_DIR) -> Catalog:
    """Merges every ``.po`` file of a language into one catalog.

    :param language: Language code, e.g. ``en``.
    :param directory: Folder holding one sub-folder per language.
    :return: Catalog with all translations; empty when the language has no files.
    :raises ValueError: when two files translate the same text differently, so the
        translation in use would depend on the order of the files.
    """
    merged = Catalog(locale=language)
    seen: dict[object, tuple[str, object]] = {}
    for path in sorted((directory / language).glob("*.po")):
        with path.open("rb") as handle:
            catalog = read_po(handle, locale=language)
        for message in catalog:
            if not message.id or not message.string or message.fuzzy:
                continue
            key = (message.id, message.context) if message.context else message.id
            if key in seen and seen[key][1] != message.string:
                raise ValueError(
                    f"{path.name} und {seen[key][0]} übersetzen {message.id!r} verschieden"
                )
            seen[key] = (path.name, message.string)
            merged[message.id] = message
    return merged


@lru_cache
def translations(language: str) -> NullTranslations:
    """Loads the translations of a language once; German needs none.

    :param language: Language code.
    :return: Translations object; for the source language one that returns the ids.
    """
    if language == SOURCE_LANGUAGE:
        return NullTranslations()
    buffer = BytesIO()
    write_mo(buffer, read_catalogs(language))
    buffer.seek(0)
    return Translations(buffer)


def current_language() -> Language:
    """Returns the language of the running request.

    :return: Language code; the source language outside a request.
    """
    return _current.get()


def set_language(language: Language) -> object:
    """Switches the language of the running context, e.g. for a command or a test.

    :param language: Supported language code.
    :return: Token for ``reset_language``.
    """
    return _current.set(language)


def reset_language(token: object) -> None:
    """Restores the language from before ``set_language``.

    :param token: Token that ``set_language`` returned.
    """
    _current.reset(token)  # type: ignore[arg-type]


def gettext(message: str) -> str:
    """Translates a text into the language of the request.

    :param message: German text, the message id.
    :return: Translation, or the German text when there is none.
    """
    return translations(current_language()).ugettext(message)


def ngettext(singular: str, plural: str, number: int) -> str:
    """Translates a text whose form depends on a number.

    :param singular: German text for one.
    :param plural: German text for several.
    :param number: The number that picks the form.
    :return: Fitting form in the language of the request.
    """
    return translations(current_language()).ungettext(singular, plural, number)


def pgettext(context: str, message: str) -> str:
    """Translates a text whose meaning depends on a context, e.g. "Satz" (set or sentence).

    :param context: Short English context name.
    :param message: German text.
    :return: Translation in the language of the request.
    """
    return translations(current_language()).upgettext(context, message)


def lazy_gettext(message: str) -> LazyProxy:
    """Marks a text that is defined at import time and translated when it is shown.

    :param message: German text.
    :return: Proxy that behaves like the translated string.
    """
    return LazyProxy(gettext, message, enable_cache=False)


def lazy_pgettext(context: str, message: str) -> LazyProxy:
    """Like :func:`lazy_gettext` for a text whose German word means different things.

    :param context: Short English context name.
    :param message: German text.
    :return: Proxy that behaves like the translated string.
    """
    return LazyProxy(pgettext, context, message, enable_cache=False)


def N_(message: str) -> str:  # noqa: N802 - the usual gettext name
    """Marks a text for extraction without translating it.

    :param message: German text.
    :return: The same text; the caller translates it with ``gettext`` when showing it.
    """
    return message


_ = gettext
_l = lazy_gettext


def best_match(header: str | None) -> Language | None:
    """Picks the first supported language from an ``Accept-Language`` header.

    :param header: Header value, e.g. ``en-GB,en;q=0.9,de;q=0.8``.
    :return: Supported language code, or ``None`` when the browser names none.
    """
    if not header:
        return None
    ranked: list[tuple[float, int, str]] = []
    for index, part in enumerate(header.split(",")):
        tag, _sep, params = part.strip().partition(";")
        quality = 1.0
        if params.strip().startswith("q="):
            try:
                quality = float(params.strip()[2:])
            except ValueError:
                quality = 0.0
        if tag and quality > 0:
            ranked.append((-quality, index, tag.split("-")[0].lower()))
    for _quality, _index, code in sorted(ranked):
        if code in SUPPORTED:
            return code  # type: ignore[return-value]
    return None


def cookie_value(header: str | None, name: str) -> str | None:
    """Reads one cookie from a ``Cookie`` header.

    :param header: Header value, e.g. ``a=1; tutti_language=en``.
    :param name: Name of the cookie.
    :return: Its value, or ``None`` when it is missing.
    """
    for part in (header or "").split(";"):
        key, _sep, value = part.strip().partition("=")
        if key == name:
            return value
    return None


def use_user_language(scope: Scope, language: str | None) -> None:
    """Switches the running request to the language the user chose at their account (#922).

    Called once the user is loaded, after ``LanguageMiddleware`` decided with cookie and header
    only. Without a choice, or for an unsupported value, nothing changes. Works for code that runs
    later in the same request (the context variable) and for ``Content-Language`` (the scope).

    :param scope: ASGI scope of the request.
    :param language: ``User.language``, may be empty.
    """
    if language in SUPPORTED:
        scope["language"] = language
        _current.set(language)  # type: ignore[arg-type]


def choose_language(chosen: str | None, accept_language: str | None, default: Language) -> Language:
    """Decides the language of a request (see the module docstring for the order).

    :param chosen: Language from the cookie, or ``None`` to follow the browser.
    :param accept_language: ``Accept-Language`` header of the request.
    :param default: ``DEFAULT_LANGUAGE`` of the installation.
    :return: Supported language code.
    """
    if chosen in SUPPORTED:
        return chosen  # type: ignore[return-value]
    return best_match(accept_language) or default


class LanguageMiddleware:
    """Sets the language of every HTTP request before the routes run.

    It reads only the cookie and the header, so its place in the middleware stack does not matter.
    """

    def __init__(self, app: ASGIApp, *, default: Callable[[], Language]) -> None:
        """Wraps the ASGI app.

        :param app: Inner ASGI app.
        :param default: Returns ``DEFAULT_LANGUAGE``; a callable, so tests can change settings.
        """
        self.app = app
        self.default = default

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Chooses the language, runs the request with it and names it in the answer.

        :param scope: ASGI scope.
        :param receive: ASGI receive channel.
        :param send: ASGI send channel.
        """
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        headers = Headers(scope=scope)
        # The menu's cookie is a choice for the web pages; API clients name their language in
        # Accept-Language only, so a browser session never changes what an app gets
        api = scope.get("path", "").startswith("/api/")
        chosen = None if api else cookie_value(headers.get("cookie"), LANGUAGE_COOKIE)
        language = choose_language(chosen, headers.get("accept-language"), self.default())
        scope["language"] = language
        token = _current.set(language)

        async def send_with_language(message: Message) -> None:
            # Tells clients (the native apps) which language the texts of the answer are in,
            # and caches that the answer depends on the language. A route may set its own.
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                # The scope holds the final language: a logged-in user's own choice replaces the
                # first guess once the user is loaded
                headers.setdefault("Content-Language", scope.get("language", language))
                vary = headers.get("vary")
                if not vary:
                    headers["Vary"] = "Accept-Language"
                elif "accept-language" not in vary.lower():
                    headers["Vary"] = f"{vary}, Accept-Language"
            await send(message)

        try:
            await self.app(scope, receive, send_with_language)
        finally:
            _current.reset(token)


def babel_locale() -> Locale:
    """Returns the Babel locale of the request for dates and numbers.

    :return: ``de_DE`` or ``en_US``.
    """
    return Locale.parse("de_DE" if current_language() == "de" else "en_US")


def format_day(value: date) -> str:
    """Formats a day as the language writes it: ``07.12.2026`` or ``Dec 7, 2026``.

    English uses the month name, because 12/7 reads as July 12 in most of the world.

    :param value: The day.
    :return: Short date.
    """
    if current_language() == "de":
        return value.strftime("%d.%m.%Y")
    return babel_format_date(value, format="medium", locale=babel_locale())


def weekday_day(value: date) -> str:
    """Writes a day with its weekday, e.g. ``Samstag, 04.07.2027``.

    :param value: The day.
    :return: The text.
    """
    return f"{babel_format_date(value, 'EEEE', locale=babel_locale())}, {format_day(value)}"


def format_day_month(value: date) -> str:
    """Formats a day without its year, like a birthday: ``24.12.`` or ``Dec 24``.

    :param value: The day.
    :return: Day and month.
    """
    if current_language() == "de":
        return value.strftime("%d.%m.")
    return babel_format_skeleton("MMMd", value, locale=babel_locale())


def format_day_long(value: date) -> str:
    """Formats a day in words: ``7. Dezember 2026`` or ``December 7, 2026``.

    :param value: The day.
    :return: Long date.
    """
    return babel_format_date(value, format="long", locale=babel_locale())


def format_moment(value: datetime) -> str:
    """Formats a local date and time: ``07.12.2026, 14:30`` or ``Dec 7, 2026, 2:30 PM``.

    :param value: Local timestamp.
    :return: Date and time.
    """
    if current_language() == "de":
        return value.strftime("%d.%m.%Y, %H:%M")
    day = babel_format_date(value, format="medium", locale=babel_locale())
    return f"{day}, {babel_format_time(value, format='short', locale=babel_locale())}"


def format_number(value: int | float | Decimal, digits: int | None = None) -> str:
    """Formats a number with the separators of the language: ``1.234,5`` or ``1,234.5``.

    :param value: The number.
    :param digits: Fixed number of decimals, or ``None`` to keep them as they are.
    :return: Formatted number.
    """
    if digits is None:
        return babel_format_decimal(value, locale=babel_locale())
    pattern = "#,##0" + ("." + "0" * digits if digits else "")
    return babel_format_decimal(value, format=pattern, locale=babel_locale())


def format_money(amount: Decimal) -> str:
    """Formats euros as the language writes them: ``1299,00 €`` or ``€1,299.00``.

    German keeps the notation of the forms (``tutti.purchase.format_cost``), without a thousands
    separator, so an amount reads the same on every page.

    :param amount: Finite amount in euros.
    :return: Amount with two decimals and the currency.
    """
    if current_language() == "de":
        return f"{amount:.2f}".replace(".", ",") + " €"
    return babel_format_currency(amount, "EUR", locale=babel_locale())


def format_money_grouped(amount: Decimal, digits: int = 2) -> str:
    """Formats euros for reading with a thousands separator: ``1.250,50 €`` or ``€1,250.50``.

    ``format_money`` keeps the plain notation of the forms; this one is for amounts that are only
    read, like the amount of a decision, where a long number is hard to take in without it.

    :param amount: Finite amount in euros.
    :param digits: Decimals, 0 for whole euros.
    :return: Amount with the thousands separator of the language and the currency.
    """
    if current_language() == "de":
        plain = f"{amount:,.{digits}f}"
        return plain.translate(str.maketrans(",.", ".,")) + " €"
    pattern = "¤#,##0" + ("." + "0" * digits if digits else "")
    return babel_format_currency(
        amount, "EUR", format=pattern, locale=babel_locale(), currency_digits=False
    )


def language_choices() -> Iterable[tuple[str, str]]:
    """Lists the languages for the user menu, each in its own name.

    :return: Pairs of code and name.
    """
    return [(code, LANGUAGE_NAMES[code]) for code in SUPPORTED]
