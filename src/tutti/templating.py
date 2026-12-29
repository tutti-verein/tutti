# SPDX-License-Identifier: AGPL-3.0-or-later
"""Jinja environment shared by all routes, with gettext (#559), labels and date filters.

Templates of the core live in ``templates/``, each module brings its own folder and the names that
only its templates use (see ``tutti.modules``). The core folder is searched first, then the module
folders.
"""

from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

from fastapi.templating import Jinja2Templates
from jinja2 import ChoiceLoader, Environment, FileSystemLoader
from markupsafe import Markup, escape
from sqlalchemy.orm import object_session

from tutti import i18n
from tutti.admin.back_link import back_label
from tutti.auth.csrf import csrf_token
from tutti.avatars import avatar_url
from tutti.build_info import RELEASE_STAGE, build_info, changelog_url, commit_url, license_url
from tutti.clock import to_local, today
from tutti.conditions import condition_choices, condition_label
from tutti.display_text import is_default_unit, shown_unit
from tutti.flash import take_flashes
from tutti.forms import errors_at
from tutti.groups.role_admin import log_action_label, log_detail
from tutti.groups.roles import display_role_name
from tutti.groups.service import visible_groups
from tutti.history.anonymous import shown_recipient
from tutti.i18n import _, _l, format_money, format_money_grouped
from tutti.loans.terms import terms_blocks
from tutti.markdown_text import render_linked_text, render_markdown, text_linker
from tutti.models import (
    ASSIGNABLE_ROLES,
    Group,
    ScoreSetStatus,
    Setlist,
    SetlistKind,
    SetlistSortMode,
    SetlistStatus,
    User,
)
from tutti.models.base import utc_now
from tutti.modules import (
    MODULES,
    app_admin_nav,
    group_sidebar,
    module_enabled,
    module_template_dirs,
    page_note,
)
from tutti.onboarding import onboarding_hint
from tutti.palette import ACCENTS
from tutti.parts import TUNINGS
from tutti.purchase import format_cost, has_purchase
from tutti.return_page import return_page
from tutti.static_assets import STATIC_DIR, install_versioned_url_for
from tutti.stats.charts import chart_view
from tutti.stats.charts import format_number as format_figure
from tutti.stored_text import amount_text
from tutti.ui import accent_key, color_mode, language_choice, link_preview
from tutti.web_links import display_url

PACKAGE_DIR = Path(__file__).parent

SCORE_STATUS_LABELS = {
    ScoreSetStatus.COMPLETE: _l("Vollständig"),
    ScoreSetStatus.INCOMPLETE: _l("Unvollständig"),
    ScoreSetStatus.MISSING: _l("Fehlt"),
}


def setlist_label(setlist: Setlist) -> str:
    """Names what a setlist is: the type of an event, or "Mappe" for a repertoire folder (#853).

    :param setlist: The setlist; an event has its type loaded with it.
    :return: Name of the type, or the label of a folder in the language of the reader.
    """
    if setlist.kind == SetlistKind.REPERTOIRE or setlist.type is None:
        return str(_("Mappe"))
    return setlist.type.name


SETLIST_SORT_LABELS = {
    SetlistSortMode.MANUAL: _l("Manuell"),
    SetlistSortMode.ALPHABETICAL: _l("Alphabetisch je Kategorie"),
}
SETLIST_STATUS_LABELS = {
    SetlistStatus.PLANNED: _l("geplant"),
    SetlistStatus.PLAYED: _l("gespielt"),
}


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
    """Formats a date as the language of the request writes it, timestamps in the local time zone.

    :param value: Date or UTC timestamp, may be ``None``.
    :return: Date as ``DD.MM.YYYY`` (German) or ``Dec 7, 2026`` (English), empty for ``None``.
    """
    if value is None:
        return ""
    # Timestamps are stored in UTC, shortly after midnight that is still the previous day
    local_value = to_local(value) if isinstance(value, datetime) else value
    return i18n.format_day(local_value)


def money(amount: Decimal | int | None) -> str:
    """Formats euros on a page in the notation of the request; forms keep ``format_cost``.

    :param amount: Amount in euros, ``None`` for none.
    :return: ``180,00 €`` or ``€180.00``, empty for ``None``.
    """
    return "" if amount is None else format_money(Decimal(amount))


def money_grouped(amount: Decimal | int | None) -> str:
    """Formats euros for reading, with a thousands separator, in the notation of the request.

    :param amount: Amount in euros, ``None`` for none.
    :return: ``1.250,50 €`` or ``€1,250.50``, empty for ``None``.
    """
    return "" if amount is None else format_money_grouped(Decimal(amount))


def format_history_value(value: object, amount: bool = False) -> str:
    """Formats a value of the history for reading: ISO dates and amounts as the language writes.

    The history keeps values as JSON, dates arrive as ``YYYY-MM-DD`` text, amounts as decimal
    text like ``1299.00`` (older ones as ``1299,00 €``, #581).

    :param value: Stored value.
    :param amount: Whether the field holds euros (``HistoryKind.amounts``); text that is no
        amount stays as it is.
    :return: Readable text, ``–`` for empty values, yes or no for a flag.
    """
    if value is None or value == "" or value == []:
        return "–"
    if isinstance(value, bool):
        return _("Ja") if value else _("Nein")
    if amount and isinstance(value, str | int | float):
        return str(amount_text(value))
    if isinstance(value, list):
        return ", ".join(str(item) for item in value)
    if isinstance(value, str) and len(value) == 10 and value[4] == "-" and value[7] == "-":
        try:
            return format_date(date.fromisoformat(value))
        except ValueError:
            return value
    return str(value)


def format_datetime(value: datetime) -> str:
    """Formats a UTC timestamp as local date and time in the language of the request.

    :param value: Timezone-aware timestamp.
    :return: Text like ``17.04.2027, 19:30`` or ``Apr 17, 2027, 7:30 PM``.
    """
    return i18n.format_moment(to_local(value))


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
        # gettext in templates (#559): {{ _("…") }}, {{ ngettext(…) }} and {% trans %}
        extensions=["jinja2.ext.i18n"],
    )
)
templates.env.install_gettext_callables(  # type: ignore[attr-defined]
    i18n.gettext, i18n.ngettext, newstyle=True, pgettext=i18n.pgettext
)
# What only the templates of one module use, the names of the core below come after it
for _module in MODULES:
    templates.env.globals.update(_module.template_globals)
    templates.env.filters.update(_module.template_filters)
# url_for('static', ...) appends the content hash of the file (#679)
install_versioned_url_for(templates.env, STATIC_DIR)
templates.env.globals["current_language"] = i18n.current_language
templates.env.globals["language_choices"] = i18n.language_choices
templates.env.globals["format_number"] = i18n.format_number
templates.env.globals["group_sidebar"] = group_sidebar
templates.env.globals["module_page_note"] = page_note
templates.env.globals["onboarding_hint"] = onboarding_hint
templates.env.globals["app_admin_nav"] = app_admin_nav
templates.env.globals["admin_back_label"] = back_label
templates.env.globals["module_enabled"] = module_enabled
templates.env.globals["color_mode"] = color_mode
templates.env.globals["language_choice"] = language_choice
templates.env.globals["accent_key"] = accent_key
# Generic Open Graph values of the head (base.html, #589)
templates.env.globals["link_preview"] = link_preview
templates.env.globals["user_groups"] = user_groups
templates.env.globals["initials"] = initials
# Tunings offered in the forms of parts, lineups and profiles (#282)
templates.env.globals["tunings"] = TUNINGS
# Today in UTC like the loans count it (_loan.html: overdue)
templates.env.globals["today_date"] = today
# Purchase data of score sets and items (_purchase.html)
templates.env.globals["format_cost"] = format_cost
# Euros on pages in the notation of the request, forms keep format_cost
templates.env.filters["money"] = money
templates.env.filters["money_grouped"] = money_grouped
templates.env.globals["has_purchase"] = has_purchase
# Charts of start pages and statistics (_chart.html, #373)
templates.env.globals["chart_view"] = chart_view
templates.env.globals["format_figure"] = format_figure
# Conditions of loans as a select field and their German labels (_condition.html, #492)
templates.env.globals["condition_choices"] = condition_choices
templates.env.filters["condition_label"] = condition_label
# Headings and paragraphs of loan terms, by the rules of the slip (_terms.html, #437)
templates.env.globals["terms_blocks"] = terms_blocks
templates.env.globals["avatar_url"] = avatar_url
templates.env.globals["ACCENTS"] = ACCENTS
templates.env.globals["csrf_token"] = csrf_token
templates.env.globals["return_page"] = return_page
templates.env.globals["take_flashes"] = take_flashes
# For the macros of _field_error.html: the message of a refusal by the name of its field (#1264)
templates.env.globals["errors_at"] = errors_at
templates.env.globals["ASSIGNABLE_ROLES"] = ASSIGNABLE_ROLES
templates.env.globals["now"] = utc_now
# Version and changelog of the running build (sidebar, changelog modal, app administration)
templates.env.globals["build_info"] = build_info
templates.env.globals["release_stage"] = RELEASE_STAGE
templates.env.globals["changelog_url"] = changelog_url
templates.env.globals["commit_url"] = commit_url
templates.env.globals["license_url"] = license_url
templates.env.globals["role_label"] = display_role_name
# Details of the audit log of roles in the language of the reader (#581)
templates.env.globals["role_log_detail"] = log_detail
templates.env.globals["role_log_action"] = log_action_label
templates.env.globals["SCORE_STATUS_LABELS"] = SCORE_STATUS_LABELS
templates.env.globals["setlist_label"] = setlist_label
templates.env.globals["SETLIST_SORT_LABELS"] = SETLIST_SORT_LABELS
templates.env.globals["SETLIST_STATUS_LABELS"] = SETLIST_STATUS_LABELS
# Free texts as Markdown without raw HTML (#594)
templates.env.filters["markdown"] = render_markdown
templates.env.filters["linked_text"] = render_linked_text
templates.env.globals["text_linker"] = text_linker
templates.env.filters["date_de"] = format_date
# Day without the year, e.g. a birthday in a list (#1103)
templates.env.filters["day_month"] = i18n.format_day_month
templates.env.filters["datetime_de"] = format_datetime
templates.env.filters["history_value"] = format_history_value
templates.env.filters["breakable_address"] = breakable_address
# Web address without scheme and "www." for reading, e.g. on the setlist print view (#530)
templates.env.filters["display_url"] = display_url
# Names of recipients: an anonymised one in the language of the reader (#586)
templates.env.filters["recipient"] = shown_recipient
# Unit of an item or stock: the stored default "Stück" in the language of the page (#579)
templates.env.filters["unit_label"] = shown_unit
# "Stück" whatever the case or empty (#579): {% if item.unit is default_unit %}
templates.env.tests["default_unit"] = is_default_unit
