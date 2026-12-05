# SPDX-License-Identifier: AGPL-3.0-or-later
"""Jinja environment shared by all routes, with German labels and date filters.

Templates of the core live in ``templates/``, each module brings its own folder (see
``tutti.modules``). The core folder is searched first, then the module folders.
"""

from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path

from fastapi.templating import Jinja2Templates
from jinja2 import ChoiceLoader, Environment, FileSystemLoader
from markupsafe import Markup, escape
from sqlalchemy.orm import object_session

from tutti.admin.back_link import back_label
from tutti.auth.csrf import csrf_token
from tutti.avatars import avatar_url
from tutti.build_info import RELEASE_STAGE, build_info, changelog_url, commit_url, license_url
from tutti.clock import to_local, today
from tutti.conditions import condition_choices, condition_label
from tutti.flash import take_flashes
from tutti.groups.service import visible_groups
from tutti.loans.terms import terms_blocks
from tutti.models import (
    ASSIGNABLE_ROLES,
    Group,
    ScoreSetStatus,
    SetlistKind,
    SetlistSortMode,
    SetlistStatus,
    User,
)
from tutti.models.base import utc_now
from tutti.modules import (
    app_admin_nav,
    group_sidebar,
    group_tiles,
    module_enabled,
    module_template_dirs,
)
from tutti.modules.noten.catalog.columns import SCORE_COLUMNS, cell_text, columns_of
from tutti.modules.noten.catalog.service import format_duration
from tutti.onboarding import onboarding_hint
from tutti.palette import ACCENTS
from tutti.parts import TUNINGS
from tutti.purchase import format_cost, has_purchase
from tutti.stats.charts import chart_view
from tutti.ui import accent_key, color_mode
from tutti.web_links import display_url

PACKAGE_DIR = Path(__file__).parent
STATIC_DIR = PACKAGE_DIR / "static"

SCORE_STATUS_LABELS = {
    ScoreSetStatus.COMPLETE: "Vollständig",
    ScoreSetStatus.INCOMPLETE: "Unvollständig",
    ScoreSetStatus.MISSING: "Fehlt",
}
SETLIST_KIND_LABELS = {
    SetlistKind.CONCERT: "Konzert",
    SetlistKind.REHEARSAL: "Probe",
    SetlistKind.PARADE: "Umzug",
    SetlistKind.REPERTOIRE: "Mappe",
}
SETLIST_SORT_LABELS = {
    SetlistSortMode.MANUAL: "Manuell",
    SetlistSortMode.ALPHABETICAL: "Alphabetisch je Kategorie",
}
SETLIST_STATUS_LABELS = {SetlistStatus.PLANNED: "geplant", SetlistStatus.PLAYED: "gespielt"}


def user_groups(user: User | None) -> list[Group]:
    """Lists the groups of a user for the group switch in the user menu.

    Uses the session the user was loaded with, so templates need no database argument.

    :param user: Logged-in user or ``None``.
    :return: Groups in German sort order, empty without a user.
    """
    session = object_session(user) if user is not None else None
    if session is None:
        return []
    return list(visible_groups(session, user))


def initials(name: str) -> str:
    """Builds the initials shown instead of a profile picture.

    :param name: Display name.
    :return: First letters of the first and last word, upper case, at most two.
    """
    words = name.split()
    if not words:
        return "?"
    letters = words[0][0] + (words[-1][0] if len(words) > 1 else "")
    return letters.upper()


def format_date(value: date | None) -> str:
    """Formats a date in German notation, timestamps in the local time zone.

    :param value: Date or UTC timestamp, may be ``None``.
    :return: Date as ``DD.MM.YYYY`` or an empty string for ``None``.
    """
    if value is None:
        return ""
    # Timestamps are stored in UTC, shortly after midnight that is still the previous day
    local_value = to_local(value) if isinstance(value, datetime) else value
    return local_value.strftime("%d.%m.%Y")


def format_history_value(value: object, amount: bool = False) -> str:
    """Formats a value of the history for reading: ISO dates and amounts in German notation.

    The history keeps values as JSON, dates arrive as ``YYYY-MM-DD`` text, amounts as decimal
    text like ``1299.00``.

    :param value: Stored value.
    :param amount: Whether the field holds euros (``HistoryKind.amounts``); text that is no
        decimal number, e.g. an amount stored already formatted, stays as it is.
    :return: Readable text, ``–`` for empty values.
    """
    if value is None or value == "" or value == []:
        return "–"
    if amount and isinstance(value, str | int | float):
        try:
            number = Decimal(str(value))
        except InvalidOperation:
            return str(value)
        return f"{format_cost(number)} €" if number.is_finite() else str(value)
    if isinstance(value, list):
        return ", ".join(str(item) for item in value)
    if isinstance(value, str) and len(value) == 10 and value[4] == "-" and value[7] == "-":
        try:
            return format_date(date.fromisoformat(value))
        except ValueError:
            return value
    return str(value)


def format_datetime(value: datetime) -> str:
    """Formats a UTC timestamp as local date and time in German notation.

    :param value: Timezone-aware timestamp.
    :return: Text like ``17.04.2027, 19:30``.
    """
    return to_local(value).strftime("%d.%m.%Y, %H:%M")


def breakable_address(address: str) -> Markup:
    """Escapes an e-mail address and allows a line break after ``@`` and every dot.

    An address has no spaces, so without these hints a browser cannot wrap it and it runs out of
    its box on a phone (#81). The hints are invisible when the address fits.

    :param address: E-Mail address as stored.
    :return: Escaped markup with ``<wbr>`` after ``@`` and ``.``.
    """
    return Markup(str(escape(address)).replace("@", "@<wbr>").replace(".", ".<wbr>"))


_template_dirs = [PACKAGE_DIR / "templates", *module_template_dirs()]
templates = Jinja2Templates(
    env=Environment(
        loader=ChoiceLoader([FileSystemLoader(directory) for directory in _template_dirs]),
        autoescape=True,
    )
)
templates.env.globals["group_sidebar"] = group_sidebar
templates.env.globals["onboarding_hint"] = onboarding_hint
templates.env.globals["app_admin_nav"] = app_admin_nav
templates.env.globals["admin_back_label"] = back_label
templates.env.globals["group_tiles"] = group_tiles
templates.env.globals["module_enabled"] = module_enabled
templates.env.globals["color_mode"] = color_mode
templates.env.globals["accent_key"] = accent_key
templates.env.globals["user_groups"] = user_groups
templates.env.globals["initials"] = initials
# Tunings offered in the forms of parts, lineups and profiles (#282)
templates.env.globals["tunings"] = TUNINGS
# Today in UTC like the loans count it (_loan.html: overdue)
templates.env.globals["today_date"] = today
# Purchase data of score sets and items (_purchase.html)
templates.env.globals["format_cost"] = format_cost
templates.env.globals["has_purchase"] = has_purchase
# Charts of start pages and statistics (_chart.html, #373)
templates.env.globals["chart_view"] = chart_view
# Conditions of loans as a select field and their German labels (_condition.html, #492)
templates.env.globals["condition_choices"] = condition_choices
templates.env.filters["condition_label"] = condition_label
# Headings and paragraphs of loan terms, by the rules of the slip (_terms.html, #437)
templates.env.globals["terms_blocks"] = terms_blocks
templates.env.globals["avatar_url"] = avatar_url
templates.env.globals["ACCENTS"] = ACCENTS
templates.env.globals["SCORE_COLUMNS"] = SCORE_COLUMNS
templates.env.globals["columns_of"] = columns_of
templates.env.globals["cell_text"] = cell_text
templates.env.globals["csrf_token"] = csrf_token
templates.env.globals["take_flashes"] = take_flashes
templates.env.globals["ASSIGNABLE_ROLES"] = ASSIGNABLE_ROLES
templates.env.globals["now"] = utc_now
# Version and changelog of the running build (sidebar, changelog modal, app administration)
templates.env.globals["build_info"] = build_info
templates.env.globals["release_stage"] = RELEASE_STAGE
templates.env.globals["changelog_url"] = changelog_url
templates.env.globals["commit_url"] = commit_url
templates.env.globals["license_url"] = license_url
templates.env.globals["SCORE_STATUS_LABELS"] = SCORE_STATUS_LABELS
templates.env.globals["SETLIST_KIND_LABELS"] = SETLIST_KIND_LABELS
templates.env.globals["SETLIST_SORT_LABELS"] = SETLIST_SORT_LABELS
templates.env.globals["SETLIST_STATUS_LABELS"] = SETLIST_STATUS_LABELS
templates.env.filters["date_de"] = format_date
templates.env.filters["datetime_de"] = format_datetime
templates.env.filters["history_value"] = format_history_value
templates.env.filters["duration"] = format_duration
templates.env.filters["breakable_address"] = breakable_address
# Web address without scheme and "www." for reading, e.g. on the setlist print view (#530)
templates.env.filters["display_url"] = display_url
