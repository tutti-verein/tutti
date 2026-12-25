# SPDX-License-Identifier: AGPL-3.0-or-later
"""JSON routes of the setup for donation receipts, ``…/accounting/setup/donations`` (#700).

The API of ``donation_setup_routes.py``. Reading needs ``buchhaltung.lesen``, changes
``buchhaltung.einrichten``. Tax number and tax office are part of the general settings
(``setup_api.py``).
"""

from datetime import date
from typing import Annotated

from fastapi import APIRouter, File, Request, Response, UploadFile, status
from pydantic import Field

from tutti.access import ApiGroupAccess, GroupContext, refuse_assistant
from tutti.api.answers import PDF, PNG, file_answer
from tutti.api.models import BlankText, Omittable, OptionalText, RequestModel, ResponseModel
from tutti.db import DbSession
from tutti.i18n import _
from tutti.models import DonationReceiptKind, NoticeKind
from tutti.modules.buchhaltung import donation_receipts, donation_setup
from tutti.modules.buchhaltung.access import SETUP, ApiAccountingSetupAccess, account_scope
from tutti.modules.buchhaltung.answers import api_change
from tutti.modules.buchhaltung.donation_receipt_routes import send_pdf
from tutti.modules.buchhaltung.donation_setup import TEXT_LIMITS
from tutti.modules.buchhaltung.donation_setup_routes import send_signature
from tutti.ratelimit import enforce

router = APIRouter(prefix="/api/v1/g/{slug}/accounting/setup/donations", tags=["accounting"])


class DonationSettingsOut(ResponseModel):
    """What the donation receipts say about the club."""

    club_name: OptionalText
    street: OptionalText
    postal_code: OptionalText
    city: OptionalText
    notice_kind: NoticeKind | None = Field(description="Notice of the tax office")
    notice_date: date | None
    notice_period: OptionalText = Field(description="Last assessment period, not for `statutes`")
    notice_valid_until: date | None = Field(description="Last day receipts can be issued with it")
    purposes: OptionalText = Field(description='As they follow on "Förderung"')
    fees_deductible: bool = Field(description="Membership fees are tax deductible as well")
    machine_reported_on: date | None = Field(
        description="Day the tax office was told about receipts without a signature by hand"
    )
    signer: OptionalText
    has_signature: bool
    machine_ready: bool = Field(
        description="New receipts for gifts of money are valid without a signature by hand"
    )
    problems: list[str] = Field(
        description="Why no receipt can be issued now, in the language of the request"
    )


class DonationSettingsPatch(RequestModel):
    """Changes of the settings; fields left out stay."""

    club_name: BlankText = Field(None, max_length=TEXT_LIMITS["club_name"])
    street: BlankText = Field(None, max_length=TEXT_LIMITS["street"])
    postal_code: BlankText = Field(None, max_length=TEXT_LIMITS["postal_code"])
    city: BlankText = Field(None, max_length=TEXT_LIMITS["city"])
    notice_kind: NoticeKind | None = Field(None, description="`null` empties it")
    notice_date: date | None = Field(None, description="Not in the future, `null` empties it")
    notice_period: BlankText = Field(None, max_length=TEXT_LIMITS["notice_period"])
    purposes: BlankText = Field(None, max_length=TEXT_LIMITS["purposes"])
    fees_deductible: Omittable[bool] = None
    machine_reported_on: date | None = Field(
        None, description="Not in the future, `null` empties it"
    )
    signer: BlankText = Field(None, max_length=TEXT_LIMITS["signer"])


def _settings_out(ctx: GroupContext, db: DbSession) -> DonationSettingsOut:
    """Builds the settings for an answer.

    :param ctx: Group context.
    :param db: Database session.
    :return: The settings.
    """
    found = donation_setup.read_setup(db, account_scope(ctx))
    row = found.donations
    computed = {"notice_valid_until", "has_signature", "machine_ready", "problems"}
    return DonationSettingsOut(
        **{
            name: getattr(row, name)
            for name in DonationSettingsOut.model_fields
            if name not in computed
        },
        notice_valid_until=donation_setup.valid_until(row),
        has_signature=row.signature_key is not None,
        machine_ready=donation_setup.machine_ready(row),
        problems=donation_setup.problems(found),
    )


def _refuse_signature(ctx: GroupContext) -> None:
    """Keeps an assistant away from what makes receipts valid without a signature by hand.

    :param ctx: Group context.
    :raises HTTPException: 403 for a call through the MCP server.
    """
    refuse_assistant(ctx, _("Das Einrichten der Unterschrift für Zuwendungsbestätigungen"))


@router.get("")
def get_donation_settings(ctx: ApiGroupAccess, db: DbSession) -> DonationSettingsOut:
    """Reads the settings.

    :param ctx: Group context.
    :param db: Database session.
    :return: The settings.
    """
    return _settings_out(ctx, db)


@router.patch("")
def patch_donation_settings(
    ctx: ApiAccountingSetupAccess, db: DbSession, body: DonationSettingsPatch
) -> DonationSettingsOut:
    """Changes the settings.

    :param ctx: Group context with ``buchhaltung.einrichten``.
    :param db: Database session.
    :param body: The changes.
    :return: The settings.
    :raises HTTPException: 403 when an assistant changes who signs or the day of the notification.
    """
    if {"machine_reported_on", "signer"} & body.model_fields_set:
        _refuse_signature(ctx)
    with api_change(db):
        donation_setup.update(db, account_scope(ctx), body.model_dump(exclude_unset=True))
    return _settings_out(ctx, db)


@router.get("/signature", response_class=Response, responses=file_answer(PNG, ranges=True))
def get_donation_signature(
    request: Request, ctx: ApiAccountingSetupAccess, db: DbSession
) -> Response:
    """Sends the picture of the signature, only to who may change it.

    :param request: Current request.
    :param ctx: Group context with ``buchhaltung.einrichten``.
    :param db: Database session.
    :return: The picture as PNG.
    :raises HTTPException: 403 for an assistant, 404 when there is none.
    """
    _refuse_signature(ctx)
    return send_signature(request, ctx, db)


@router.put("/signature")
def put_donation_signature(
    request: Request,
    ctx: ApiAccountingSetupAccess,
    db: DbSession,
    file: Annotated[UploadFile, File(description="PNG or JPEG, at most 2 MB")],
) -> DonationSettingsOut:
    """Stores the picture of the signature, instead of the former one.

    :param request: Current request.
    :param ctx: Group context with ``buchhaltung.einrichten``.
    :param db: Database session.
    :param file: The picture.
    :return: The settings.
    :raises HTTPException: 403 for an assistant, 422 when it is no usable picture.
    """
    _refuse_signature(ctx)
    enforce(request, "upload", str(ctx.user.id))
    with api_change(db):
        donation_setup.store_signature(
            db, request.app.state.settings, account_scope(ctx), file.file
        )
    return _settings_out(ctx, db)


@router.delete("/signature", status_code=status.HTTP_204_NO_CONTENT)
def delete_donation_signature(
    request: Request, ctx: ApiAccountingSetupAccess, db: DbSession
) -> Response:
    """Deletes the picture of the signature; new receipts are signed by hand then.

    :param request: Current request.
    :param ctx: Group context with ``buchhaltung.einrichten``.
    :param db: Database session.
    :return: Empty answer.
    :raises HTTPException: 403 for an assistant.
    """
    _refuse_signature(ctx)
    with api_change(db):
        donation_setup.remove_signature(db, request.app.state.settings, account_scope(ctx))
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/sample", response_class=Response, responses=file_answer(PDF))
def get_donation_sample(
    request: Request,
    ctx: ApiGroupAccess,
    db: DbSession,
    kind: DonationReceiptKind = DonationReceiptKind.MONEY,
) -> Response:
    """Sends a specimen with the settings of the club, marked "MUSTER".

    :param request: Current request.
    :param ctx: Group context.
    :param db: Database session.
    :param kind: The template.
    :return: The PDF.
    :raises HTTPException: 409 while something is missing in the settings.
    """
    with api_change(db):
        content = donation_receipts.sample(
            db,
            request.app.state.settings,
            account_scope(ctx),
            kind,
            with_signature=ctx.can(SETUP),
        )
    return send_pdf(f"muster-{kind.value}.pdf", content)
