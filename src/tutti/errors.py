# SPDX-License-Identifier: AGPL-3.0-or-later
"""Exception handlers that render errors as German HTML pages, or as JSON below /api/."""

import logging
from collections.abc import Mapping, Sequence
from typing import Any

from fastapi import Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, PlainTextResponse, Response
from sqlalchemy import inspect
from starlette.exceptions import HTTPException

from tutti.api.errors import (
    ApiError,
    detail_of,
    error_body,
    fields_of_request,
    is_default_detail,
    refusal,
    validation_fields,
)
from tutti.auth.csrf import origin_of
from tutti.i18n import N_, SOURCE_LANGUAGE, _, reset_language, set_language
from tutti.input_limits import InputLimitError
from tutti.observability import REQUEST_ID_HEADER
from tutti.security_headers import build_security_headers
from tutti.static_assets import REVALIDATE
from tutti.templating import templates

logger = logging.getLogger(__name__)

# A refused entry of a form: after one of these, ``modal-retry.js`` takes the user back to the
# page of the form and opens its modal again with the message (#790). Other errors (403, 404, ...)
# are no refusals of an entry.
FORM_REFUSAL_STATUSES = frozenset({400, 409, 422})

DEFAULT_MESSAGES = {
    403: N_("Dafür fehlt dir die Berechtigung."),
    404: N_("Diese Seite gibt es nicht."),
}
CRASHED = N_("In Tutti ist ein Fehler aufgetreten. Bitte versuche es später noch einmal.")


def is_api_request(request: Request) -> bool:
    """Tells whether a request addresses the JSON API, whose errors are JSON and not pages.

    :param request: Request that failed.
    :return: ``True`` below ``/api/``.
    """
    return request.url.path.startswith("/api/")


class FieldError(HTTPException):
    """A refused form value that names its form field.

    Raised like any ``HTTPException``. A form in a modal shows the message at the field when it
    opens again (``modal-retry.js``, #790), other callers see an ordinary error.

    :param status_code: HTTP status, ``400`` for a value the server cannot take.
    :param detail: German message for the user.
    :param field: ``name`` of the form field the message belongs to.
    """

    def __init__(self, status_code: int, detail: str, field: str) -> None:
        super().__init__(status_code, detail)
        self.field = field


def forget_unreadable_user(request: Request) -> None:
    """Takes the signed-in user off a request whose session was rolled back and closed (#1200).

    The rollback of a route leaves the user without values and the closed session cannot read them
    again, so the layout of the error page would fail over them. It then shows no menu.

    :param request: Request that failed.
    """
    user = getattr(request.state, "user", None)
    if user is None:
        return
    state = inspect(user)
    if state.detached and state.expired:
        request.state.user = None


async def render_http_error(request: Request, error: HTTPException) -> Response:
    """Renders an HTTP error on the error page.

    The English default details of the framework are replaced by messages in the language of the
    request, details set by a route are shown as they are.

    :param request: Request that failed.
    :param error: Raised HTTP exception with status, detail and headers.
    :return: Error page with the status code and headers of the exception.
    """
    if is_api_request(request):
        return JSONResponse(
            error_body(error.status_code, detail_of(error), fields_of_request(request)),
            status_code=error.status_code,
            headers=error.headers,
        )
    forget_unreadable_user(request)
    detail, field = detail_of(error), getattr(error, "field", None)
    # A page may share a function with the API that raises an ``ApiError``
    if isinstance(error, ApiError):
        detail = error.detail["message"]
        field = next((refused["field"] for refused in error.detail["errors"]), None)
    message = (
        _(DEFAULT_MESSAGES.get(error.status_code, N_("Das hat nicht geklappt.")))
        if is_default_detail(error.status_code, detail)
        else detail
    )
    return templates.TemplateResponse(
        request,
        "error.html",
        {
            "message": message,
            "refused_form": error.status_code in FORM_REFUSAL_STATUSES,
            "refused_field": field,
        },
        status_code=error.status_code,
        headers=error.headers,
    )


async def render_refused_input(request: Request, error: InputLimitError) -> Response:
    """Answers an input that is too long or too large with 422 (#1233).

    :param request: Request that failed.
    :param error: The refusal of a service.
    :return: The error with the message at its field, as a page or JSON.
    """
    refused = refusal(status.HTTP_422_UNPROCESSABLE_CONTENT, error)
    # The modal of a form shows the message there
    refused.field = error.field  # type: ignore[attr-defined]
    return await render_http_error(request, refused)


async def render_crash(request: Request, error: Exception) -> Response:
    """Answers a request that crashed; Starlette logs the exception and raises it again.

    :param request: Request that failed.
    :param error: What was raised, never shown.
    :return: Status 500: the shape of every error for the API, else the error page.
    """
    del error
    # Starlette answers a crash outside of every middleware of the app: language and id of the
    # request are gone from the context by then, the scope still has them
    scope = request.scope
    language = scope.get("language", SOURCE_LANGUAGE)
    headers = {"Content-Language": language}
    if request_id := scope.get("request_id"):
        headers[REQUEST_ID_HEADER] = request_id
    token = set_language(language)
    try:
        if not is_api_request(request):
            return _crash_page(request, headers)
        return JSONResponse(error_body(500), status_code=500, headers=headers)
    finally:
        reset_language(token)


def _crash_page(request: Request, headers: dict[str, str]) -> Response:
    """Builds the error page for a crash, without the database.

    :param request: Request that failed.
    :param headers: Headers of the answer so far.
    :return: The page, plain text when even that cannot be built.
    """
    # The session of the database may be broken; the layout must not touch the signed-in user
    request.state.user = None
    try:
        idp_origin = origin_of(request.app.state.settings.oidc_issuer)
        return templates.TemplateResponse(
            request,
            "error.html",
            {"message": _(CRASHED)},
            status_code=500,
            # What the middlewares would have added
            headers=headers | build_security_headers(idp_origin) | {"Cache-Control": REVALIDATE},
        )
    except Exception:  # the crash may have come before the session was read
        logger.exception("The error page could not be built")
        return PlainTextResponse("Internal Server Error", status_code=500, headers=headers)


def refused_input(errors: Sequence[Mapping[str, Any]]) -> tuple[str, str]:
    """Says what is wrong with the first field of a form FastAPI refused (#1264).

    :param errors: ``errors()`` of the validation error.
    :return: Message for the user and name of the field in the form, ``name#2`` for the third of
        a repeated one; without a field an empty name.
    """
    message = _("Die Eingabe ist ungültig. Bitte prüfe das Formular.")
    first = next((item for item in errors if item["loc"][0] == "body" and item["loc"][1:]), None)
    if first is None:
        return message, ""
    name, *line = first["loc"][1:]
    if first["type"] in ("missing", "string_too_short"):
        message = _("Hier fehlt eine Angabe.")
    elif first["type"] == "string_too_long":
        limit = first["ctx"]["max_length"]
        message = _("Der Text darf höchstens {limit} Zeichen haben.").format(limit=limit)
    return message, f"{name}#{line[0]}" if line and isinstance(line[0], int) else str(name)


async def render_validation_error(request: Request, error: RequestValidationError) -> Response:
    """Renders invalid form or query input as a 422 error page.

    :param request: Request that failed.
    :param error: Validation error, its details are shown only to API clients.
    :return: Error page with status 422; it names the field, so the form can show it there.
    """
    if is_api_request(request):
        refused = {"errors": validation_fields(error.errors())}
        return JSONResponse(
            error_body(status.HTTP_422_UNPROCESSABLE_CONTENT, refused),
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
        )
    message, field = refused_input(error.errors())
    return templates.TemplateResponse(
        request,
        "error.html",
        {"message": message, "refused_form": True, "refused_field": field},
        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
    )
