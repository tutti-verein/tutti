# SPDX-License-Identifier: AGPL-3.0-or-later
"""The one shape of every error below ``/api/`` (#1111).

``{"detail": {"code", "message", "errors": [{"field", "message"}], …}}``: ``code`` is what an app
acts on, ``message`` what it shows, ``errors`` names the fields of the request that were refused.
Some codes carry more keys (a full counter its limit, a conflict the current version).

Routes raise what they always did. ``refusal`` turns the error of a service into the answer and
takes code and field from it, ``ApiError`` is for a refusal the route finds itself. A plain
``HTTPException`` is fine where the status says it all; ``error_body`` then names the code after
the status. A ``409`` the route raises itself always needs a code of its own
(``tests/test_api_errors.py``), as an app has to tell "load again and merge" from "this never
works"; the error of a service without one becomes ``conflict``.
"""

from collections.abc import Iterable, Mapping, Sequence
from http import HTTPStatus
from typing import Any, get_args, get_origin

from babel.support import LazyProxy
from fastapi import HTTPException, Request, status
from pydantic import ConfigDict, Field
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.formparsers import MultiPartException

from tutti.api.models import ResponseModel
from tutti.error_codes import CONFLICT_CODES
from tutti.i18n import N_, _

# Code of a refusal that names none; anything else is ``error``
STATUS_CODES = {
    400: "bad_request",
    401: "unauthorized",
    403: "forbidden",
    404: "not_found",
    405: "method_not_allowed",
    409: "conflict",
    410: "gone",
    413: "too_large",
    416: "range_not_satisfiable",
    422: "invalid",
    429: "too_many_requests",
    500: "server_error",
    502: "upstream_failed",
    503: "unavailable",
}
STATUS_MESSAGES = {
    401: N_("Anmeldung erforderlich."),
    403: N_("Dafür fehlt dir die Berechtigung."),
    404: N_("Das gibt es nicht oder nicht mehr."),
    422: N_("Die Eingabe ist ungültig."),
}
FAILED = N_("Das hat nicht geklappt.")
# What FastAPI says about a body it cannot read at all
UNREADABLE_BODY = "There was an error parsing the body"
UNREADABLE_MESSAGE = N_("Tutti konnte die Angaben nicht lesen. Bitte versuche es noch einmal.")
# Limits Starlette sets for a form, by a part of what it says about them
FORM_LIMITS = {
    "exceeded maximum size": N_("Ein Feld enthält zu viel Text. Bitte kürze ihn."),
    "Too many": N_("Das sind zu viele Dateien oder Felder auf einmal. Bitte teile sie auf."),
}
# Where FastAPI found a value; the app knows its own request and only needs the name
PLACES = frozenset({"body", "query", "path", "header", "cookie"})
# Stands for the place of a line in a body that is a list itself, before the names of its fields
ANY_LINE = "*."


class ErrorField(ResponseModel):
    """A field of the request that was refused."""

    field: str = Field(
        description="Name of the field or parameter; inside a list or object the path to it, e.g. "
        "`entries.2.title`"
    )
    message: str = Field(description="What is wrong with it")


class ErrorDetail(ResponseModel):
    """What went wrong. Some codes come with more keys, see “Fehler” in the documentation."""

    model_config = ConfigDict(extra="allow")

    code: str = Field(
        description="What an app acts on, e.g. `version_conflict`; treat an unknown code like the "
        "status"
    )
    message: str = Field(description="Text for the user, in the language of the request")
    errors: list[ErrorField] = Field(
        description="The refused fields of the request, empty when it is about none of them"
    )


class ErrorOut(ResponseModel):
    """The answer to every request that failed (status 400 and above)."""

    detail: ErrorDetail


class ApiError(HTTPException):
    """A refusal with a code, raised by a route of the API.

    :param status_code: HTTP status.
    :param code: What an app acts on.
    :param message: Text for the user, already translated; empty for the one of the status.
    :param fields: Refused fields as pairs of name and message.
    :param more: Further keys of ``detail`` that belong to the code; JSON values.
    :param headers: Extra headers.
    """

    def __init__(
        self,
        status_code: int,
        code: str,
        message: str = "",
        *,
        fields: Iterable[tuple[str, str]] = (),
        more: Mapping[str, Any] | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        super().__init__(
            status_code,
            {
                **(more or {}),
                "code": code,
                "message": message,
                "errors": [{"field": name, "message": text} for name, text in fields],
            },
            headers,
        )


def refusal(status_code: int, error: Exception, **more: Any) -> ApiError:
    """Turns the error of a service into the answer.

    :param status_code: HTTP status. ``422`` becomes ``409`` when the code says that the object
        stands in the way and not the request (``error_codes.CONFLICT_CODES``).
    :param error: The error; ``str()`` is the text for the user. ``api_code`` is the code, without
        one it follows the status. ``field`` names a field of the request.
    :param more: Further keys of ``detail``; JSON values.
    :return: The exception to raise.
    """
    message = str(error)
    field = getattr(error, "field", None)
    code = getattr(error, "api_code", "")
    if code in CONFLICT_CODES and status_code == status.HTTP_422_UNPROCESSABLE_CONTENT:
        status_code = status.HTTP_409_CONFLICT
    return ApiError(
        status_code,
        code or code_of(status_code),
        message,
        fields=[(field, message)] if field and message else (),
        more=more,
    )


def refused_field(field: str, message: str) -> ApiError:
    """Refuses one field of a request.

    :param field: Its name, in a list or object the path to it (``entries.2.text``).
    :param message: Text for the user, translated.
    :return: The 422 to raise, for a value the route checks itself.
    """
    return ApiError(
        status.HTTP_422_UNPROCESSABLE_CONTENT, "invalid", message, fields=[(field, message)]
    )


def code_of(status_code: int) -> str:
    """Names the code of a status, for a refusal without one of its own.

    :param status_code: HTTP status.
    :return: The code.
    """
    return STATUS_CODES.get(status_code, "error")


def is_default_detail(status_code: int, detail: object) -> bool:
    """Tells whether a detail says nothing of its own, only the English text of the framework.

    :param status_code: HTTP status.
    :param detail: ``detail`` of the exception.
    :return: ``True`` for none, for the name of the status, which Starlette fills in when a route
        gives no detail.
    """
    if not detail:
        return True
    try:
        return detail == HTTPStatus(status_code).phrase
    except ValueError:  # a status Python has no name for
        return False


def detail_of(error: StarletteHTTPException) -> Any:
    """Gives the detail of an error, with an own text where the framework could not read a body.

    Starlette turns each limit of its form parser into a ``400`` with an English, technical text;
    only the exception it was handling then tells that it is one of these.

    :param error: The exception that ended the request.
    :return: The translated text for a body the framework refused, else ``detail`` as it is.
    """
    if isinstance(error.__context__, MultiPartException):
        for words, message in FORM_LIMITS.items():
            if words in error.__context__.message:
                return _(message)
        return _(UNREADABLE_MESSAGE)
    return _(UNREADABLE_MESSAGE) if error.detail == UNREADABLE_BODY else error.detail


def error_body(
    status_code: int, detail: Any = None, known_fields: Mapping[str, str] | None = None
) -> dict[str, Any]:
    """Builds the body of a failed request from whatever the route raised.

    :param status_code: HTTP status.
    :param detail: ``detail`` of the exception: nothing, a text or a dict with ``message`` and
        maybe ``code``, ``errors`` and more.
    :param known_fields: Names the request can have, by the name a service uses for them. A
        service may name the field of the web form instead; such an entry is left out, its message
        stands in ``message`` anyway. ``None`` keeps all. Where the body is a list, a field starts
        with the place of its line (``1.url``) and the name with ``ANY_LINE``.
    :return: The body.
    """
    given = dict(detail) if isinstance(detail, Mapping) else {"message": detail}
    message = given.pop("message", None)
    message = str(message) if isinstance(message, str | LazyProxy) else ""
    if is_default_detail(status_code, message):
        message = _(STATUS_MESSAGES.get(status_code, FAILED))
    errors = []
    for entry in given.pop("errors", ()):
        if known_fields is None:
            errors.append(entry)
            continue
        place, name, prefix = "", entry["field"], ""
        line, dot, inside = name.partition(".")
        if dot and line.isdecimal():
            place, name, prefix = f"{line}.", inside, ANY_LINE
        name, dot, rest = name.partition(".")
        if known := known_fields.get(f"{prefix}{name}"):
            errors.append({**entry, "field": f"{place}{known}{dot}{rest}"})
    code = given.pop("code", "") or code_of(status_code)
    return {"detail": {**given, "code": code, "message": message, "errors": errors}}


def validation_fields(errors: Sequence[Mapping[str, Any]]) -> list[dict[str, str]]:
    """Names the fields FastAPI refused.

    :param errors: ``errors()`` of the validation error.
    :return: Entries for ``errors``; a body that is no JSON at all has an empty ``field``.
    """
    found = []
    for item in errors:
        place = list(item["loc"])
        if place and place[0] in PLACES:
            place = place[1:]
        found.append({"field": ".".join(str(part) for part in place), "message": item["msg"]})
    return found


def fields_of_request(request: Request) -> dict[str, str] | None:
    """Lists the names a request to the matched route can have: body fields and parameters.

    :param request: The request.
    :return: The names by the name inside the server (a time of day is ``starts_at`` there and
        ``start_time`` outside), ``None`` when no route matched. The fields of a line start with
        ``ANY_LINE`` where the body is a list.
    """
    route = request.scope.get("route")
    dependant = getattr(route, "dependant", None)
    if dependant is None:
        return None
    names: dict[str, str] = {}
    pending = [dependant]
    while pending:
        current = pending.pop()
        pending.extend(current.dependencies)
        names.update((p.alias, p.alias) for p in (*current.query_params, *current.path_params))
        for param in current.body_params:
            names[param.alias] = param.alias
            annotation = param.field_info.annotation
            lines = get_origin(annotation) is list
            # A body that may be left out is ``Model | None``
            for model in get_args(annotation) if lines else (annotation, *get_args(annotation)):
                for name, field in getattr(model, "model_fields", {}).items():
                    outside = field.alias or name
                    prefix = ANY_LINE if lines else ""
                    names[f"{prefix}{name}"] = names[f"{prefix}{outside}"] = outside
    return names
