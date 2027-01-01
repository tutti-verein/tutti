# SPDX-License-Identifier: AGPL-3.0-or-later
"""Pages of the printed parts musicians still need (#1467).

``/part-requests`` is the work list of the Notenwart (``noten.schreiben``): who waits for which
part, grouped by musician or by piece, with the PDFs to print. ``/part-requests/mine`` belongs to
the member: ask for a part, see how far it is, take an open request back. The buttons on the page
of a score set and in "Meine Mappe" lead to the same two actions; the dialog of the Notenwart asks
for the musician on top. A refused form goes back to its page, where the dialog opens again.
"""

import uuid
from collections.abc import Collection, Sequence
from itertools import groupby
from typing import Annotated
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, Form, Query, Request
from fastapi.responses import HTMLResponse, Response
from sqlalchemy.orm import Session

from tutti.access import GroupContext, MemberAccess
from tutti.admin.instruments import list_instruments
from tutti.db import DbSession
from tutti.flash import flash, flash_refusal
from tutti.groups.routes import not_found, redirect_to
from tutti.i18n import _, ngettext
from tutti.models import PartRequest, PartRequestReason, PartRequestStatus
from tutti.modules.noten.access import WriteAccess
from tutti.modules.noten.part_requests import service
from tutti.modules.noten.part_requests.download import print_response
from tutti.modules.noten.part_requests.service import (
    PartKey,
    PartRequestError,
    PartRequestFilter,
    PartRequestSort,
    Person,
    Wanted,
)
from tutti.ratelimit import enforce
from tutti.stats.daily import count_download
from tutti.templating import templates

router = APIRouter(prefix="/g/{slug}/part-requests", tags=["noten"])

PAGE_SIZE = 50
STATUS_BADGES = {
    PartRequestStatus.OPEN: "nw-badge-warn",
    PartRequestStatus.READY: "nw-badge-accent",
    PartRequestStatus.HANDED_OVER: "nw-badge-ok",
    PartRequestStatus.DECLINED: "nw-badge-muted",
}
# Pages with a dialog of this module, for the way back; anything else leads to the list
_BACK = ("scores", "folder")


def form_context(ctx: GroupContext, db: Session) -> dict[str, object]:
    """Collects what the dialog "Noten anfragen" needs on every page that has it.

    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :return: Values for the template.
    """
    own = service.own_parts(ctx.membership) if ctx.is_member else []
    return {
        "reasons": service.REASON_LABELS,
        "own_parts": service.own_options(own),
        "instruments": list_instruments(db),
    }


def piece_context(
    ctx: GroupContext, db: Session, score_set_ids: Collection[uuid.UUID]
) -> dict[str, object]:
    """Collects what a page with known pieces shows about printed parts: a score set, a folder.

    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :param score_set_ids: The score sets of the page.
    :return: Values for the template; ``requested`` are the pieces the member waits for.
    """
    own = service.own_parts(ctx.membership) if ctx.is_member else []
    return {
        "request_reasons": service.REASON_LABELS,
        "request_parts": service.own_options(own),
        "requested": service.pending_sets(db, ctx.membership, score_set_ids)
        if ctx.is_member and score_set_ids
        else set(),
    }


class ListView:
    """The part of the list a page shows, from its address or from the form of an action."""

    def __init__(
        self,
        which: PartRequestFilter = PartRequestFilter.PENDING,
        q: Annotated[str, Query(max_length=200)] = "",
        sort: PartRequestSort = PartRequestSort.PERSON,
        page: Annotated[int, Query(ge=1, le=10000)] = 1,
    ) -> None:
        """Reads the filters.

        :param which: Filter by status.
        :param q: Text in the name or the title.
        :param sort: Order and grouping.
        :param page: Page from 1.
        """
        self.which = which
        self.q = q.strip()
        self.sort = sort
        self.page = page

    def query(self, **changes: object) -> str:
        """Builds the query string of the same view.

        :param changes: Values that differ.
        :return: The query string with everything that is not the default.
        """
        values = {"which": self.which, "q": self.q, "sort": self.sort, "page": self.page}
        defaults = {"which": "pending", "q": "", "sort": "person", "page": 1}
        values.update(changes)
        return urlencode({k: str(v) for k, v in values.items() if v != defaults[k]})


View = Annotated[ListView, Depends()]


def _list_url(ctx: GroupContext, request: Request) -> str:
    """Builds the address of the list an action came from.

    The forms carry the query of the list as it was. A refused dialog only opens again on exactly
    the same address (``modal-retry.js``), so it is not put together anew.

    :param ctx: Group context of the request.
    :param request: Current request of the action.
    :return: The path with the query.
    """
    query = request.url.query
    return f"/g/{ctx.group.slug}/part-requests" + (f"?{query}" if query else "")


def grouped(
    requests: Sequence[PartRequest], sort: PartRequestSort
) -> list[tuple[str, list[PartRequest]]]:
    """Puts the rows of a page together by musician or by piece.

    :param requests: The rows in the order of ``sort``.
    :param sort: What they are grouped by.
    :return: Heading and rows of each group. Two members of the same name stay apart.
    """

    def key(each: PartRequest) -> tuple[str, uuid.UUID | None]:
        """Tells what a row belongs to.

        :param each: The row.
        :return: The heading and the id behind it.
        """
        if sort == PartRequestSort.PERSON:
            return each.name, each.membership_id
        return each.piece_title, each.score_set_id

    return [(heading, list(rows)) for (heading, _id), rows in groupby(requests, key=key)]


@router.get("", response_class=HTMLResponse)
def part_request_list(
    request: Request, ctx: WriteAccess, db: DbSession, view: View
) -> HTMLResponse:
    """Shows who still needs which part.

    :param request: Current request.
    :param ctx: Group context with ``noten.schreiben``.
    :param db: Database session of the request.
    :param view: Filters, order and page.
    :return: Rendered page.
    """

    def load() -> tuple[list[PartRequest], int]:
        """Reads the page of the view.

        :return: The rows and the number of all.
        """
        return service.list_requests(
            db,
            ctx.group,
            which=view.which,
            q=view.q,
            sort=view.sort,
            limit=PAGE_SIZE,
            offset=(view.page - 1) * PAGE_SIZE,
        )

    found, total = load()
    if total and not found:
        # The last row of the last page was just dealt with
        view.page = -(-total // PAGE_SIZE)
        found, total = load()
    files = {each.id: service.matching_files(each) for each in found}
    return templates.TemplateResponse(
        request,
        "part_requests/list.html",
        {
            "ctx": ctx,
            "view": view,
            "groups": grouped(found, view.sort),
            "files": files,
            "total": total,
            "pages": max(1, -(-total // PAGE_SIZE)),
            "filters": PartRequestFilter,
            "statuses": service.STATUS_LABELS,
            "badges": STATUS_BADGES,
            **form_context(ctx, db),
        },
    )


class RequestForm:
    """The fields of the dialog "Noten anfragen", the same on every page."""

    def __init__(
        self,
        reason: Annotated[PartRequestReason, Form()],
        title: Annotated[str, Form(max_length=1000)] = "",
        part_key: Annotated[str, Form(max_length=200)] = "",
        instrument_id: Annotated[str, Form(max_length=40)] = "",
        tuning: Annotated[str, Form(max_length=200)] = "",
        part: Annotated[str, Form(max_length=200)] = "",
        note: Annotated[str, Form(max_length=5000)] = "",
        score_set: Annotated[list[uuid.UUID] | None, Form()] = None,
        back: Annotated[str, Form(max_length=20)] = "",
        back_id: Annotated[uuid.UUID | None, Form()] = None,
        query: Annotated[str, Form(max_length=2000)] = "",
    ) -> None:
        """Reads the form.

        :param reason: Why the part is needed.
        :param title: The piece as typed, on the pages of the list.
        :param part_key: The part of a select (``PartKey.key``), empty for the one of the profile.
        :param instrument_id: The instrument, where the part is typed.
        :param tuning: Its tuning.
        :param part: Its part.
        :param note: Remark for the Notenwart.
        :param score_set: The score sets, where the piece is known.
        :param back: Page that sent the form, ``scores`` or ``folder``; empty for a list.
        :param back_id: Score set or setlist of that page.
        :param query: The query of that page, so its filters stay and a refused dialog opens again.
        """
        self.reason = reason
        self.title = title
        self.part_key = part_key
        self.instrument_id = instrument_id
        self.tuning = tuning
        self.part = part
        self.note = note
        self.score_sets = score_set or []
        self.back = back
        self.back_id = back_id
        self.query = query

    def wanted(self, db: Session, ctx: GroupContext) -> list[Wanted]:
        """Turns the form into the parts it asks for.

        :param db: Database session.
        :param ctx: Group context of the request.
        :return: One part per piece.
        :raises PartRequestError: Without a piece or for an unknown instrument.
        :raises HTTPException: 404 for a score set of another group.
        """
        chosen = PartKey.read(self.part_key)
        if chosen is not None:
            part = (chosen.instrument_id, chosen.tuning, chosen.part)
        else:
            part = (self._instrument(), self.tuning, self.part)
        if self.back in _BACK:
            # A piece twice in a setlist (an encore) is asked for once
            ids = dict.fromkeys(self.score_sets)
            sets = [service.score_set_of(db, ctx.group, each) for each in ids]
            if None in sets:
                raise not_found()
            return [Wanted(each, "", *part) for each in sets]
        score_set = service.find_score_set(db, ctx.group, self.title)
        return [Wanted(score_set, self.title, *part)]

    def _instrument(self) -> uuid.UUID | None:
        """Reads the instrument of the select.

        :return: Its id, ``None`` when nothing is chosen.
        :raises PartRequestError: For anything a select would not send.
        """
        try:
            return uuid.UUID(self.instrument_id) if self.instrument_id else None
        except ValueError as error:
            raise PartRequestError(_("Das Instrument gibt es nicht."), "instrument_id") from error

    def target(self, ctx: GroupContext, otherwise: str) -> str:
        """Finds the page that sent the form.

        :param ctx: Group context of the request.
        :param otherwise: Path below ``/part-requests`` for a form of a list.
        :return: The address.
        """
        query = f"?{self.query}" if self.query else ""
        if self.back in _BACK and self.back_id is not None:
            return f"/g/{ctx.group.slug}/{self.back}/{self.back_id}{query}"
        return f"/g/{ctx.group.slug}/part-requests{otherwise}{query}"


EnteredRequest = Annotated[RequestForm, Depends()]


def _create(
    request: Request,
    ctx: GroupContext,
    db: Session,
    form: RequestForm,
    person: Person | str,
    otherwise: str,
) -> Response:
    """Stores what a dialog asks for and leads back to its page.

    :param request: Current request, the message is queued in its session.
    :param ctx: Group context of the request.
    :param db: Database session, committed here.
    :param form: The form.
    :param person: Who needs the parts, or the name as typed.
    :param otherwise: Path below ``/part-requests`` for a form of a list.
    :return: Redirect, with a refusal when nothing was stored.
    """
    target = form.target(ctx, otherwise)
    try:
        if isinstance(person, str):
            person = service.person_of(db, ctx.group, person)
        stored = service.create(
            db,
            ctx.group,
            ctx.user,
            person,
            form.wanted(db, ctx),
            form.reason,
            form.note,
            in_list=False,
        )
    except PartRequestError as error:
        db.rollback()
        flash_refusal(request, error, error.field)
        return redirect_to(target)
    db.commit()
    text = ngettext("%(num)s Stimme eingetragen.", "%(num)s Stimmen eingetragen.", len(stored))
    flash(request, text % {"num": len(stored)})
    return redirect_to(target)


@router.post("", response_model=None)
def add_part_request(
    request: Request,
    ctx: WriteAccess,
    db: DbSession,
    form: EnteredRequest,
    person_name: Annotated[str, Form(max_length=1000)] = "",
) -> Response:
    """Notes what a musician needs.

    :param request: Current request.
    :param ctx: Group context with ``noten.schreiben``.
    :param db: Database session of the request.
    :param form: Pieces, part and reason.
    :param person_name: The musician; a name of exactly one member means the member.
    :return: Redirect to the page of the dialog.
    :raises HTTPException: 404 for a score set of another group.
    """
    return _create(request, ctx, db, form, person_name, "")


@router.get("/mine", response_class=HTMLResponse)
def my_part_requests(
    request: Request,
    ctx: MemberAccess,
    db: DbSession,
    page: Annotated[int, Query(ge=1, le=10000)] = 1,
) -> HTMLResponse:
    """Shows a member what they asked for and how far it is.

    :param request: Current request.
    :param ctx: Group context of a member.
    :param db: Database session of the request.
    :param page: Page from 1.
    :return: Rendered page.
    """
    found, total = service.own_requests(
        db, ctx.membership, limit=PAGE_SIZE, offset=(page - 1) * PAGE_SIZE
    )
    return templates.TemplateResponse(
        request,
        "part_requests/mine.html",
        {
            "ctx": ctx,
            "requests": found,
            "page": page,
            "pages": max(1, -(-total // PAGE_SIZE)),
            "statuses": service.STATUS_LABELS,
            "badges": STATUS_BADGES,
            **form_context(ctx, db),
        },
    )


@router.post("/mine", response_model=None)
def ask_for_part(
    request: Request, ctx: MemberAccess, db: DbSession, form: EnteredRequest
) -> Response:
    """Asks the Notenwart for a printed part.

    :param request: Current request.
    :param ctx: Group context of a member.
    :param db: Database session of the request.
    :param form: Pieces, part and reason.
    :return: Redirect to the page of the dialog.
    :raises HTTPException: 404 for a score set of another group.
    """
    return _create(request, ctx, db, form, service.member_person(ctx.membership), "/mine")


@router.post("/mine/{request_id}/withdraw", response_model=None)
def withdraw_part_request(
    request: Request, ctx: MemberAccess, db: DbSession, request_id: uuid.UUID
) -> Response:
    """Takes an own open request back.

    :param request: Current request.
    :param ctx: Group context of a member.
    :param db: Database session of the request.
    :param request_id: The request.
    :return: Redirect to the own requests.
    :raises HTTPException: 404 for a request of somebody else.
    """
    try:
        service.withdraw(db, ctx.membership, request_id)
    except LookupError as error:
        raise not_found() from error
    except PartRequestError as error:
        db.rollback()
        flash(request, str(error), "danger", refused=False)
    else:
        db.commit()
        flash(request, _("Anfrage zurückgezogen."))
    return redirect_to(f"/g/{ctx.group.slug}/part-requests/mine")


SelectedIds = Annotated[list[uuid.UUID] | None, Form(alias="id")]


@router.post("/status", response_model=None)
def set_part_request_status(
    request: Request,
    ctx: WriteAccess,
    db: DbSession,
    status: Annotated[PartRequestStatus, Form()],
    ids: SelectedIds = None,
    answer: Annotated[str, Form(max_length=5000)] = "",
) -> Response:
    """Moves one or several requests to a state.

    :param request: Current request.
    :param ctx: Group context with ``noten.schreiben``.
    :param db: Database session of the request.
    :param status: The new state.
    :param ids: The requests.
    :param answer: What the members read next to it, needed to decline.
    :return: Redirect to the list; nothing changes when a request is gone or of another group.
    """
    try:
        changed = service.set_status(db, ctx.group, ids or [], status, answer)
    except LookupError:
        # A member took one of them back while the list was open
        db.rollback()
        text = _("Eine der Anfragen gibt es nicht mehr. Bitte wähl neu aus.")
        flash(request, text, "danger", refused=False)
    except PartRequestError as error:
        db.rollback()
        flash_refusal(request, error, error.field)
    else:
        db.commit()
        text = ngettext("%(num)s Anfrage geändert.", "%(num)s Anfragen geändert.", len(changed))
        flash(request, text % {"num": len(changed)})
    return redirect_to(_list_url(ctx, request))


@router.post("/print", response_model=None)
def print_selected(request: Request, ctx: WriteAccess, ids: SelectedIds = None) -> Response:
    """Leads from the selection of the list to its PDF, so the form token stays out of the address.

    :param request: Current request.
    :param ctx: Group context with ``noten.schreiben``.
    :param ids: The requests, at most a page of them.
    :return: Redirect to ``print.pdf``, or to the list without a selection.
    """
    if not ids:
        flash(request, _("Bitte wähl mindestens eine Anfrage aus."), "warning")
        return redirect_to(_list_url(ctx, request))
    query = urlencode([("id", str(each)) for each in ids[:PAGE_SIZE]])
    return redirect_to(f"/g/{ctx.group.slug}/part-requests/print.pdf?{query}")


@router.get("/print.pdf", response_class=Response)
def print_part_requests(
    request: Request,
    ctx: WriteAccess,
    db: DbSession,
    ids: Annotated[list[uuid.UUID], Query(alias="id", max_length=service.MAX_WANTED)],
) -> Response:
    """Sends the PDFs of the requested parts as one file to print.

    :param request: Current request.
    :param ctx: Group context with ``noten.schreiben``.
    :param db: Database session of the request, the download is counted.
    :param ids: The requests.
    :return: The PDF by person and piece.
    :raises HTTPException: 404 for a request of another group or a missing file, 409 when none has
        a PDF or all are too large together, 429 above the limit ``slips``.
    """
    enforce(request, "slips", str(ctx.user.id))
    try:
        found = service.load(db, ctx.group, ids)
    except LookupError as error:
        raise not_found() from error
    response = print_response(request, ctx.group, found)
    count_download(db, ctx.group, None)
    db.commit()
    return response


@router.post("/{request_id}/delete", response_model=None)
def delete_part_request(
    request: Request, ctx: WriteAccess, db: DbSession, request_id: uuid.UUID
) -> Response:
    """Deletes a request.

    :param request: Current request.
    :param ctx: Group context with ``noten.schreiben``.
    :param db: Database session of the request.
    :param request_id: The request.
    :return: Redirect to the list.
    :raises HTTPException: 404 for a request of another group.
    """
    try:
        service.delete_request(db, ctx.group, request_id)
    except LookupError as error:
        raise not_found() from error
    db.commit()
    flash(request, _("Anfrage gelöscht."))
    return redirect_to(_list_url(ctx, request))
