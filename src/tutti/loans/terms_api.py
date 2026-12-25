# SPDX-License-Identifier: AGPL-3.0-or-later
"""JSON routes of the loan terms (#419): read every scope, change the text of one.

Every member reads the texts, they concern whoever borrows something (the app shows them before a
member confirms a handover, #421). Changing needs the permission of the scope, the same rule as
the page in the group administration; an unknown scope answers 404, a missing permission 403, a
text over the limit 422. A read-only account refuses the change in ``load_group_context``.
"""

from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, HTTPException, Path, status
from pydantic import Field

from tutti.access import ApiGroupAccess, GroupContext
from tutti.api.errors import refusal
from tutti.api.models import OptionalText, RequestModel, ResponseModel, Shown
from tutti.db import DbSession
from tutti.loans.terms import MAX_LENGTH, ScopeTerms, TermsError, scope_terms, set_terms

router = APIRouter(prefix="/api/v1/g/{slug}/loan-terms", tags=["loans"])


class LoanTermsOut(ResponseModel):
    """The loan terms of one scope."""

    key: str = Field(description="Key of the scope, e.g. noten or inventar.instrument")
    label: str = Field(description="Name of the scope in the request language, e.g. Instrumente")
    module: str = Field(description="Key of the module the scope belongs to, e.g. inventar")
    text: OptionalText = Field(description="Plain text, `null` without terms")
    updated_at: datetime | None = Field(description="Last change, null without terms")
    editable: bool = Field(description="Whether the caller may change the text")


class LoanTermsIn(RequestModel):
    """New text of one scope."""

    # Only shown: the length is checked after the permission of the scope (403 before 422);
    # the body itself is capped by BodySizeLimitMiddleware, the text by RAW_LIMIT before cleaning
    text: Annotated[str, Shown(max_length=MAX_LENGTH)] = Field(
        description=f"Plain text, at most {MAX_LENGTH} characters after trimming; empty deletes",
    )


def terms_out(entry: ScopeTerms) -> LoanTermsOut:
    """Turns a scope with its text into the API model.

    :param entry: The scope as ``scope_terms`` lists it.
    :return: The model.
    """
    return LoanTermsOut(
        key=entry.scope.key,
        label=str(entry.scope.label),
        module=entry.module_key,
        text=entry.text,
        updated_at=entry.updated_at,
        editable=entry.editable,
    )


def all_terms(db: DbSession, ctx: GroupContext) -> list[LoanTermsOut]:
    """Lists every scope of the group with its text.

    :param db: Database session of the request.
    :param ctx: Group context of the request.
    :return: Scopes in registry order.
    """
    return [terms_out(entry) for _label, entries in scope_terms(db, ctx) for entry in entries]


@router.get("", response_model=list[LoanTermsOut])
def list_terms(ctx: ApiGroupAccess, db: DbSession) -> list[LoanTermsOut]:
    """Lists the loan terms of every scope of the modules the group has on.

    :param ctx: Group context of the API request; every member may read.
    :param db: Database session of the request.
    :return: One entry per scope, with an empty text where the group has no terms.
    """
    return all_terms(db, ctx)


@router.put("/{scope}", response_model=LoanTermsOut)
def put_terms(
    ctx: ApiGroupAccess,
    db: DbSession,
    scope: Annotated[str, Path(max_length=64)],
    body: LoanTermsIn,
) -> LoanTermsOut:
    """Replaces the loan terms of one scope; an empty text deletes them.

    :param ctx: Group context of the API request.
    :param db: Database session of the request.
    :param scope: Key of the scope.
    :param body: The new text.
    :return: The scope with its stored text.
    :raises HTTPException: 404 for an unknown scope, 403 without its permission, 422 for a text
        over the limit.
    """
    try:
        set_terms(db, ctx, scope, body.text)
    except LookupError as error:
        raise HTTPException(status.HTTP_404_NOT_FOUND) from error
    except PermissionError as error:
        raise HTTPException(status.HTTP_403_FORBIDDEN) from error
    except TermsError as error:
        raise refusal(status.HTTP_422_UNPROCESSABLE_CONTENT, error) from error
    db.commit()
    return next(entry for entry in all_terms(db, ctx) if entry.key == scope)
