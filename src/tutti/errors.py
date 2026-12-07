# SPDX-License-Identifier: AGPL-3.0-or-later
"""Exception handlers that render errors as German HTML pages, or as JSON below /api/."""

from babel.support import LazyProxy
from fastapi import Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from starlette.exceptions import HTTPException

from tutti.i18n import N_, _
from tutti.templating import templates

DEFAULT_MESSAGES = {
    403: N_("Dafür fehlt dir die Berechtigung."),
    404: N_("Diese Seite gibt es nicht."),
}


def is_api_request(request: Request) -> bool:
    """Tells whether a request addresses the JSON API, whose errors are JSON and not pages.

    :param request: Request that failed.
    :return: ``True`` below ``/api/``.
    """
    return request.url.path.startswith("/api/")


async def render_http_error(request: Request, error: HTTPException) -> Response:
    """Renders an HTTP error on the error page.

    Starlette's default details are replaced by German messages, details set by a route
    are shown as they are.

    :param request: Request that failed.
    :param error: Raised HTTP exception with status, detail and headers.
    :return: Error page with the status code and headers of the exception.
    """
    if is_api_request(request):
        return JSONResponse(
            {"detail": str(error.detail) if isinstance(error.detail, LazyProxy) else error.detail},
            status_code=error.status_code,
            headers=error.headers,
        )
    is_default_detail = error.detail in (None, "Not Found", "Forbidden")
    message = (
        _(DEFAULT_MESSAGES.get(error.status_code, N_("Das hat nicht geklappt.")))
        if is_default_detail
        else error.detail
    )
    return templates.TemplateResponse(
        request,
        "error.html",
        {"message": message},
        status_code=error.status_code,
        headers=error.headers,
    )


async def render_validation_error(request: Request, error: RequestValidationError) -> Response:
    """Renders invalid form or query input as a 422 error page.

    :param request: Request that failed.
    :param error: Validation error, its details are shown only to API clients.
    :return: Error page with status 422.
    """
    if is_api_request(request):
        jsonable_errors = [
            {"loc": list(item["loc"]), "msg": item["msg"], "type": item["type"]}
            for item in error.errors()
        ]
        return JSONResponse(
            {"detail": jsonable_errors}, status_code=status.HTTP_422_UNPROCESSABLE_CONTENT
        )
    return templates.TemplateResponse(
        request,
        "error.html",
        {"message": _("Die Eingabe ist ungültig. Bitte prüfe das Formular.")},
        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
    )
