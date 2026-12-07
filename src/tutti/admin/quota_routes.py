# SPDX-License-Identifier: AGPL-3.0-or-later
"""Quota profiles below ``/admin/quotas`` and the quota of an account, for app admins.

A profile names the limits (storage, members, groups, import pages and vision pages per month)
and the modules it includes; an empty limit means unlimited. An account gets a profile and may
override single limits. The limits apply only with ``QUOTAS_ENABLED``, the pages here work either
way so an installation can prepare them. Every route depends on ``AdminUser``.
"""

import math
import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, Response
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from tutti.access import AdminUser
from tutti.db import DbSession
from tutti.flash import flash
from tutti.groups.routes import not_found, redirect_to
from tutti.i18n import N_, _, _l
from tutti.models import Account, QuotaMetric, QuotaProfile
from tutti.modules import MODULES
from tutti.quotas.entitlements import PROFILE_FIELDS
from tutti.templating import templates

router = APIRouter(prefix="/admin")

GIB = 1024**3
# Marked with N_ and translated where shown, the texts are module constants
NAME_REQUIRED = N_("Der Name des Profils fehlt.")
NAME_TAKEN = N_("Es gibt schon ein Profil mit diesem Namen.")
METRIC_LABELS = {
    QuotaMetric.STORAGE: _l("Speicher"),
    QuotaMetric.MEMBERS: _l("Mitglieder"),
    QuotaMetric.GROUPS: _l("Gruppen"),
    QuotaMetric.IMPORT_PAGES: _l("Importseiten im Monat"),
    QuotaMetric.VISION_PAGES: _l("Seiten der Bildanalyse im Monat"),
}


class InvalidLimitError(ValueError):
    """A limit field holds something that is no usable number; the message is German."""


MAX_COUNT = 2**31 - 1
MAX_STORAGE_GIB = 2**62 // GIB


def parse_limit(text: str, metric: QuotaMetric) -> int | None:
    """Reads a limit from a form field.

    :param text: Field value; empty means unlimited. Storage is entered in GB (decimals allowed).
    :param metric: The counter the field is for.
    :return: The limit as stored (bytes for storage), ``None`` for unlimited (empty field).
    :raises InvalidLimitError: for text that is no number, a negative or non-finite number or one
        that does not fit the column; a typo must not switch a limit off.
    """
    text = text.strip().replace(",", ".")
    if not text:
        return None
    try:
        value = float(text)
    except ValueError as error:
        raise InvalidLimitError(_("„{text}“ ist keine Zahl.").format(text=text)) from error
    ceiling = MAX_STORAGE_GIB if metric == QuotaMetric.STORAGE else MAX_COUNT
    if not math.isfinite(value) or value < 0 or value > ceiling:
        raise InvalidLimitError(_("„{text}“ ist als Grenze nicht zulässig.").format(text=text))
    return int(value * GIB) if metric == QuotaMetric.STORAGE else int(value)


def display_limit(value: int | None, metric: QuotaMetric) -> str:
    """Formats a limit for a form field.

    :param value: The stored limit.
    :param metric: The counter.
    :return: Text for the field, GB for storage, empty for unlimited.
    """
    if value is None:
        return ""
    if metric == QuotaMetric.STORAGE:
        gib = value / GIB
        return str(int(gib)) if gib == int(gib) else f"{gib:.2f}"
    return str(value)


def get_profile(profile_id: uuid.UUID, user: AdminUser, db: DbSession) -> QuotaProfile:
    """Loads the profile of the path.

    :param profile_id: Id from the path.
    :param user: Logged-in app admin.
    :param db: Database session of the request.
    :return: The profile.
    :raises HTTPException: 404 for an unknown id.
    """
    profile = db.get(QuotaProfile, profile_id)
    if profile is None:
        raise not_found()
    return profile


ProfileByPath = Annotated[QuotaProfile, Depends(get_profile)]


def apply_profile(
    profile: QuotaProfile, name: str, form: dict[str, str], modules: list[str]
) -> None:
    """Copies the form values onto a profile.

    :param profile: Profile to change.
    :param name: Name as entered.
    :param form: Limit fields by metric key.
    :param modules: Ticked module keys, empty for all modules.
    :raises InvalidLimitError: for a bad limit; the profile is left unchanged then.
    """
    limits = {
        field: parse_limit(form.get(metric.value, ""), metric)
        for metric, field in PROFILE_FIELDS.items()
    }
    profile.name = " ".join(name.split())
    for field, value in limits.items():
        setattr(profile, field, value)
    known = {module.key for module in MODULES}
    chosen = [key for key in modules if key in known]
    profile.modules = chosen or None


def render_list(
    request: Request, user: AdminUser, db: DbSession, error: str | None = None
) -> HTMLResponse:
    """Renders the profile list with the form for a new profile.

    :param request: Current request.
    :param user: Logged-in app admin.
    :param db: Database session of the request.
    :param error: Message shown above the form, the status is then 400.
    :return: Rendered page.
    """
    profiles = db.scalars(select(QuotaProfile).order_by(QuotaProfile.name)).all()
    return templates.TemplateResponse(
        request,
        "admin/quotas.html",
        {
            "user": user,
            "profiles": profiles,
            "METRIC_LABELS": METRIC_LABELS,
            "MODULES": MODULES,
            "display_limit": display_limit,
            "PROFILE_FIELDS": PROFILE_FIELDS,
            "quotas_enabled": request.app.state.settings.quotas_enabled,
            "error": error,
        },
        status_code=400 if error else 200,
    )


@router.get("/quotas", response_class=HTMLResponse)
def quotas_page(request: Request, user: AdminUser, db: DbSession) -> HTMLResponse:
    """Lists the quota profiles.

    :param request: Current request.
    :param user: Logged-in app admin.
    :param db: Database session of the request.
    :return: Rendered list.
    """
    return render_list(request, user, db)


@router.post("/quotas")
async def add_profile(request: Request, user: AdminUser, db: DbSession) -> Response:
    """Creates a quota profile.

    :param request: Current request with the form.
    :param user: Logged-in app admin.
    :param db: Database session of the request.
    :return: Redirect to the list, or the list with an error.
    """
    form = await request.form()
    name = str(form.get("name", ""))
    if not name.strip():
        return render_list(request, user, db, _(NAME_REQUIRED))
    profile = QuotaProfile(name="")
    try:
        apply_profile(
            profile,
            name,
            {metric.value: str(form.get(metric.value, "")) for metric in QuotaMetric},
            [str(key) for key in form.getlist("modules")],
        )
    except InvalidLimitError as error:
        return render_list(request, user, db, str(error))
    db.add(profile)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        return render_list(request, user, db, _(NAME_TAKEN))
    flash(request, _("Profil angelegt."))
    return redirect_to("/admin/quotas")


@router.get("/quotas/{profile_id}", response_class=HTMLResponse)
def profile_page(request: Request, user: AdminUser, profile: ProfileByPath) -> HTMLResponse:
    """Shows one profile for editing.

    :param request: Current request.
    :param user: Logged-in app admin.
    :param profile: Profile from the path.
    :return: Rendered form.
    """
    return templates.TemplateResponse(
        request,
        "admin/quota_edit.html",
        {
            "user": user,
            "profile": profile,
            "METRIC_LABELS": METRIC_LABELS,
            "MODULES": MODULES,
            "display_limit": display_limit,
            "PROFILE_FIELDS": PROFILE_FIELDS,
            "error": None,
        },
    )


@router.post("/quotas/{profile_id}")
async def save_profile(
    request: Request, user: AdminUser, profile: ProfileByPath, db: DbSession
) -> Response:
    """Saves a profile; accounts that use it get the new limits at once.

    :param request: Current request with the form.
    :param user: Logged-in app admin.
    :param profile: Profile from the path.
    :param db: Database session of the request.
    :return: Redirect to the list, or the form with an error.
    """
    form = await request.form()
    name = str(form.get("name", ""))
    if not name.strip():
        return templates.TemplateResponse(
            request,
            "admin/quota_edit.html",
            {
                "user": user,
                "profile": profile,
                "METRIC_LABELS": METRIC_LABELS,
                "MODULES": MODULES,
                "display_limit": display_limit,
                "PROFILE_FIELDS": PROFILE_FIELDS,
                "error": _(NAME_REQUIRED),
            },
            status_code=400,
        )
    try:
        apply_profile(
            profile,
            name,
            {metric.value: str(form.get(metric.value, "")) for metric in QuotaMetric},
            [str(key) for key in form.getlist("modules")],
        )
    except InvalidLimitError as error:
        return render_list(request, user, db, str(error))
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        return render_list(request, user, db, _(NAME_TAKEN))
    flash(request, _("Profil gespeichert."))
    return redirect_to("/admin/quotas")


@router.post("/quotas/{profile_id}/delete")
def delete_profile(
    request: Request, user: AdminUser, profile: ProfileByPath, db: DbSession
) -> Response:
    """Deletes a profile; accounts that used it are unlimited afterwards.

    :param request: Current request, the message is queued in its session.
    :param user: Logged-in app admin.
    :param profile: Profile from the path.
    :param db: Database session of the request.
    :return: Redirect to the list.
    """
    db.delete(profile)
    db.commit()
    flash(request, _("Profil gelöscht."))
    return redirect_to("/admin/quotas")


@router.post("/accounts/{account_id}/quota")
async def set_account_quota(
    request: Request, user: AdminUser, account_id: uuid.UUID, db: DbSession
) -> Response:
    """Assigns a profile to an account and sets its own limits.

    :param request: Current request with the form.
    :param user: Logged-in app admin.
    :param account_id: Account from the path.
    :param db: Database session of the request.
    :return: Redirect to the account.
    :raises HTTPException: 404 for an unknown account or profile.
    """
    account = db.get(Account, account_id)
    if account is None:
        raise not_found()
    form = await request.form()
    profile_id = str(form.get("profile", ""))
    profile = None
    if profile_id:
        try:
            profile = db.get(QuotaProfile, uuid.UUID(profile_id))
        except ValueError:
            profile = None
        if profile is None:
            raise not_found()
    overrides: dict[str, int] = {}
    try:
        for metric in QuotaMetric:
            value = parse_limit(str(form.get(f"override_{metric.value}", "")), metric)
            if value is not None:
                overrides[metric.value] = value
    except InvalidLimitError as error:
        flash(request, str(error), "danger")
        return redirect_to(f"/admin/accounts/{account.id}")
    account.quota_profile_id = profile.id if profile else None
    account.quota_overrides = overrides or None
    db.commit()
    flash(request, _("Kontingent gespeichert."))
    return redirect_to(f"/admin/accounts/{account.id}")
