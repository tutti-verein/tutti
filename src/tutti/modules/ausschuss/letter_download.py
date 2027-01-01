# SPDX-License-Identifier: AGPL-3.0-or-later
"""Answers a page or API request with the PDF of a letter (#1433), shared by both kinds of route."""

import uuid

from fastapi import HTTPException, Request, Response, status
from sqlalchemy.orm import Session

from tutti.access import GroupContext
from tutti.filestore import content_disposition
from tutti.models import CommitteeLetter
from tutti.modules.ausschuss.letters import letter_pdf
from tutti.ratelimit import enforce


def letter_response(
    request: Request,
    db: Session,
    ctx: GroupContext,
    letter: CommitteeLetter,
    recipient_id: uuid.UUID | None,
) -> Response:
    """Draws or loads the PDF and answers with it.

    :param request: Current request, for the settings and the rate limit.
    :param db: Database session.
    :param ctx: Group context of the caller; the registry has checked the read permission.
    :param letter: Letter from the path.
    :param recipient_id: Only the letter of this recipient, ``None`` for all.
    :return: The PDF, shown in the browser and never cached.
    :raises CommitteeError: when a draft is too long to draw.
    :raises HTTPException: 404 for a recipient the letter does not have or a file that is gone, 429
        above the limit.
    """
    enforce(request, "committee_pdf", str(ctx.user.id))
    try:
        content, filename = letter_pdf(
            db, request.app.state.settings, ctx.group, letter, recipient_id
        )
    except LookupError:
        raise HTTPException(status.HTTP_404_NOT_FOUND) from None
    return Response(
        content,
        media_type="application/pdf",
        headers={
            "Content-Disposition": content_disposition("inline", filename),
            "Cache-Control": "private, no-store",
        },
    )
