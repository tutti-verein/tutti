# SPDX-License-Identifier: AGPL-3.0-or-later
"""Page of the loan terms (#419) in the group administration: ``/g/{slug}/admin/loan-terms``.

The page lists every scope of the modules the group has on (scores, the areas of the inventory),
grouped by module, each with its own form. Scopes the user may not change are shown read only, so
the texts of the club can be compared. The permission is the one of the scope
(``noten.schreiben``, ``inventar.schreiben``), the board holds all.

Below the terms the page switches the lines to sign on the slip (#420, ``loans.slip_settings``),
a setting of the whole group. The page opens for whoever runs the group
(``gruppe.verwalten``) or may change the terms of at least one scope (the write right of a lending
module, #666), and each of them may both switch the signature lines and change the terms of
their own scopes.
Non-members get 404 from ``GroupAccess``, a member with neither 403, a group without a module
with loan terms 404 (it lends nothing that a slip could print). A read-only account refuses both
forms in ``load_group_context``.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, Form, HTTPException, Request, status
from fastapi.responses import HTMLResponse, Response

from tutti.access import GroupAccess, GroupContext
from tutti.db import DbSession
from tutti.flash import flash
from tutti.groups.routes import redirect_to
from tutti.i18n import _
from tutti.loans.slip_settings import (
    SIGNATURES_ANCHOR,
    may_change_slip_settings,
    may_open_terms_page,
    slip_settings,
    store_slip_settings,
)
from tutti.loans.terms import (
    HEADING_PREFIX,
    MAX_LENGTH,
    TermsError,
    available_scopes,
    scope_terms,
    set_terms,
)
from tutti.templating import templates

router = APIRouter(prefix="/g/{slug}/admin/loan-terms", tags=["loans"])


def get_terms_context(ctx: GroupAccess) -> GroupContext:
    """Lets through whoever may change the loan terms of at least one scope or runs the group.

    :param ctx: Group context of the request.
    :return: The same context.
    :raises HTTPException: 404 when no module of the group has loan terms, 403 when the user may
        change none of them and does not run the group.
    """
    if not available_scopes(ctx.group):
        raise HTTPException(status.HTTP_404_NOT_FOUND)
    if not may_open_terms_page(ctx):
        raise HTTPException(status.HTTP_403_FORBIDDEN)
    return ctx


TermsAccess = Annotated[GroupContext, Depends(get_terms_context)]


def page_path(ctx: GroupContext) -> str:
    """Builds the path of the page.

    :param ctx: Group context of the request.
    :return: ``/g/{slug}/admin/loan-terms``.
    """
    return f"/g/{ctx.group.slug}/admin/loan-terms"


def anchor(scope: str) -> str:
    """Names the form of a scope on the page, the target after saving.

    :param scope: Key of the scope.
    :return: ``terms-inventar-clothing`` for ``inventar.clothing``.
    """
    return "terms-" + scope.replace(".", "-")


def render_page(
    request: Request,
    ctx: GroupContext,
    db: DbSession,
    *,
    failed: tuple[str, str, str] | None = None,
) -> HTMLResponse:
    """Renders the page, with status 422 when a form comes back with an error.

    :param request: Current request.
    :param ctx: Group context of the request.
    :param db: Database session of the request.
    :param failed: Scope key, entered text and message of a form that was not saved.
    :return: The page.
    """
    return templates.TemplateResponse(
        request,
        "admin/loan_terms.html",
        {
            "ctx": ctx,
            "sections": scope_terms(db, ctx),
            "failed": failed,
            "max_length": MAX_LENGTH,
            "heading_prefix": HEADING_PREFIX,
            "action": page_path(ctx),
            "slip": slip_settings(ctx.group),
            "may_change_slip": may_change_slip_settings(ctx),
            "signatures_action": f"{page_path(ctx)}/signatures",
            "signatures_anchor": SIGNATURES_ANCHOR,
        },
        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT if failed else status.HTTP_200_OK,
    )


@router.get("", response_class=HTMLResponse)
def terms_page(request: Request, ctx: TermsAccess, db: DbSession) -> HTMLResponse:
    """Shows the loan terms of every scope.

    :param request: Current request.
    :param ctx: Group context; the user may change at least one scope.
    :param db: Database session of the request.
    :return: The page.
    """
    return render_page(request, ctx, db)


@router.post("", response_model=None)
def save_terms(
    request: Request,
    ctx: TermsAccess,
    db: DbSession,
    scope: Annotated[str, Form(max_length=64)],
    # No max_length: the service checks the length after the permission (403 before 422) and
    # answers with a message at the field
    text: Annotated[str, Form()] = "",
) -> Response:
    """Saves the loan terms of one scope; an empty text deletes them.

    :param request: Current request.
    :param ctx: Group context; the user may change at least one scope.
    :param db: Database session of the request.
    :param scope: Key of the scope.
    :param text: The plain text.
    :return: Redirect to the scope on the page, or the page with the message at the field.
    :raises HTTPException: 404 for a scope no module of the group has, 403 without its permission.
    """
    try:
        stored = set_terms(db, ctx, scope, text)
    except LookupError as error:
        raise HTTPException(status.HTTP_404_NOT_FOUND) from error
    except PermissionError as error:
        raise HTTPException(status.HTTP_403_FORBIDDEN) from error
    except TermsError as error:
        db.rollback()
        return render_page(request, ctx, db, failed=(scope, text, str(error)))
    db.commit()
    label = next(entry.label for entry in available_scopes(ctx.group) if entry.key == scope)
    if stored:
        flash(request, _("Leihbedingungen „{label}“ gespeichert.").format(label=label))
    else:
        flash(request, _("Leihbedingungen „{label}“ entfernt.").format(label=label))
    return redirect_to(f"{page_path(ctx)}#{anchor(scope)}")


@router.post("/signatures", response_model=None)
def save_signatures(
    request: Request,
    ctx: TermsAccess,
    db: DbSession,
    signatures: Annotated[bool, Form()] = False,
    guardian_line: Annotated[bool, Form()] = False,
) -> Response:
    """Switches the lines to sign on the slip of the group (#420).

    An unticked box sends nothing, so a missing field is off. The guardian line is stored as
    sent, the slip only prints it together with the other lines.

    :param request: Current request.
    :param ctx: Group context; the user reaches the page.
    :param db: Database session of the request.
    :param signatures: Whether the slip prints the confirmation and the lines to sign.
    :param guardian_line: Whether it adds the line for a parent or guardian.
    :return: Redirect to the section on the page.
    :raises HTTPException: 403 for whoever neither runs the group nor writes in a lending module.
    """
    if not may_change_slip_settings(ctx):
        raise HTTPException(status.HTTP_403_FORBIDDEN)
    settings = store_slip_settings(ctx.group, signatures=signatures, guardian_line=guardian_line)
    db.commit()
    if not settings.signatures:
        flash(request, _("Der Schein druckt keine Unterschriftszeilen."))
    elif settings.guardian_line:
        flash(request, _("Der Schein druckt Unterschriftszeilen, auch für Erziehungsberechtigte."))
    else:
        flash(request, _("Der Schein druckt Unterschriftszeilen."))
    return redirect_to(f"{page_path(ctx)}#{SIGNATURES_ANCHOR}")
