# SPDX-License-Identifier: AGPL-3.0-or-later
"""Data of the page "Suche" of the committee (#600): the text typed, filters and one page of hits.

``search_page`` reads what the form sent leniently (a year or a rubric that does not fit only
switches that filter off, with a hint) and runs ``search.search`` with the right of the reader for
confidential items. The page and the API show the same hits; the template renders the marked parts
of an excerpt as ``<mark>`` and escapes every text.
"""

import uuid
from dataclasses import dataclass, field
from urllib.parse import urlencode

from sqlalchemy import extract, select
from sqlalchemy.orm import Session

from tutti.access import GroupContext
from tutti.clock import today
from tutti.i18n import _
from tutti.models import CommitteeMeeting, MeetingStatus
from tutti.modules.ausschuss.access import CONFIDENTIAL, can_read_bylaws
from tutti.modules.ausschuss.rubrics import rubrics_of
from tutti.modules.ausschuss.search import DEFAULT_LIMIT, SearchPage, clean_query, search

# Years the filter accepts, as the API does
MIN_YEAR = 1900
MAX_YEAR = 2200
# Highest page number read, so a made-up number cannot overflow the offset
MAX_PAGE = 10_000


@dataclass
class SearchView:
    """The page "Suche".

    :param query: The cleaned text searched, empty when nothing was typed.
    :param year: The year filter as a number, empty for all years.
    :param rubric: The rubric filter as an id, empty for all rubrics.
    :param years: Years to choose from, the newest first.
    :param rubrics: Rubrics to choose from: id and name.
    :param problem: Hint for a filter value that could not be used, empty otherwise.
    :param result: The page of hits, ``None`` while nothing was typed.
    :param number: Number of the page shown, from 1.
    :param pages: Number of pages, at least 1.
    :param query_string: The filters as a query string without the page, for the page links.
    """

    query: str = ""
    year: str = ""
    rubric: str = ""
    years: list[int] = field(default_factory=list)
    rubrics: list[tuple[uuid.UUID, str]] = field(default_factory=list)
    problem: str = ""
    result: SearchPage | None = None
    number: int = 1
    pages: int = 1
    query_string: str = ""


def meeting_years(db: Session, ctx: GroupContext) -> list[int]:
    """Lists the years the group had a meeting in, plus the current one.

    :param db: Database session.
    :param ctx: Group context.
    :return: The years, the newest first.
    """
    years = set(
        db.scalars(
            select(extract("year", CommitteeMeeting.day))
            .where(
                CommitteeMeeting.group_id == ctx.group.id,
                CommitteeMeeting.status != MeetingStatus.CANCELLED,
            )
            .distinct()
        )
    )
    years.add(today().year)
    return sorted((int(year) for year in years), reverse=True)


def _page_number(text: str) -> int:
    """Reads the page number from the query, leniently.

    :param text: Value sent.
    :return: The number, 1 for anything that is not a positive number.
    """
    try:
        return min(MAX_PAGE, max(1, int(text)))
    except ValueError:
        return 1


def search_page(
    db: Session, ctx: GroupContext, query: str, year: str, rubric: str, page: str
) -> SearchView:
    """Collects the page "Suche" for a reader.

    :param db: Database session.
    :param ctx: Group context of the reader.
    :param query: The text typed.
    :param year: Year filter as sent, empty for all.
    :param rubric: Rubric filter as sent (an id), empty for all.
    :param page: Page number as sent.
    :return: The data; confidential hits are neither found nor counted without the right.
    """
    view = SearchView(
        query=clean_query(query),
        years=meeting_years(db, ctx),
        rubrics=[(item.id, item.name) for item in rubrics_of(db, ctx.group)],
    )
    year_filter: int | None = None
    if year.strip():
        try:
            candidate = int(year)
        except ValueError:
            candidate = 0
        if MIN_YEAR <= candidate <= MAX_YEAR:
            year_filter, view.year = candidate, str(candidate)
            if candidate not in view.years:
                view.years = sorted({*view.years, candidate}, reverse=True)
        else:
            view.problem = _("Dieses Jahr gibt es nicht, der Filter ist aus.")
    rubric_filter: uuid.UUID | None = None
    if rubric.strip():
        names = dict(view.rubrics)
        try:
            candidate_rubric = uuid.UUID(rubric)
        except ValueError:
            candidate_rubric = None
        if candidate_rubric in names:
            rubric_filter, view.rubric = candidate_rubric, str(candidate_rubric)
        else:
            view.problem = _("Diese Rubrik gibt es nicht, der Filter ist aus.")
    if not view.query:
        return view
    view.query_string = urlencode(
        {
            key: value
            for key, value in (("q", view.query), ("year", view.year), ("rubric", view.rubric))
            if value
        }
    )
    number = _page_number(page)
    can_confidential = ctx.can(CONFIDENTIAL)
    result = _run(db, ctx, can_confidential, view, year_filter, rubric_filter, number)
    pages = max(1, -(-result.total // DEFAULT_LIMIT))
    if number > pages:
        # A page behind the last one (a stale link): show the last
        number = pages
        result = _run(db, ctx, can_confidential, view, year_filter, rubric_filter, number)
    view.result, view.number, view.pages = result, number, pages
    return view


def _run(
    db: Session,
    ctx: GroupContext,
    can_confidential: bool,
    view: SearchView,
    year: int | None,
    rubric: uuid.UUID | None,
    number: int,
) -> SearchPage:
    """Runs the search for one page.

    :param db: Database session.
    :param ctx: Group context.
    :param can_confidential: Whether the reader holds the right for confidential items.
    :param view: The page with the text.
    :param year: Year filter or ``None``.
    :param rubric: Rubric filter or ``None``.
    :param number: Page number from 1.
    :return: The page of hits.
    """
    return search(
        db,
        ctx.group,
        can_confidential,
        view.query,
        year=year,
        rubric_id=rubric,
        limit=DEFAULT_LIMIT,
        offset=(number - 1) * DEFAULT_LIMIT,
        can_read_bylaws=can_read_bylaws(ctx),
    )
