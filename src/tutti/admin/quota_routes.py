# SPDX-License-Identifier: AGPL-3.0-or-later
"""Quota profiles below ``/admin/quotas`` and the quota of an account, for app admins.

A profile names the limits (storage, members, groups, import pages and vision pages per month)
and the modules it includes; an empty limit means unlimited. An account gets a profile and may
override single limits. The limits apply only with ``QUOTAS_ENABLED``, the pages here work either
way so an installation can prepare them. Every route depends on ``AdminUser``.
"""

import uuid
from collections.abc import Mapping
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, Response
from sqlalchemy import select

from tutti.access import AdminUser
from tutti.db import DbSession
from tutti.flash import flash
from tutti.groups.routes import not_found, redirect_to
from tutti.i18n import _, _l
from tutti.models import Account, QuotaMetric, QuotaProfile
from tutti.modules import MODULES
from tutti.quotas import profiles
from tutti.quotas.entitlements import PROFILE_FIELDS
from tutti.quotas.profiles import GIB, InvalidLimitError, QuotaProfileError, parse_limit
from tutti.templating import templates

router = APIRouter(prefix="/admin")

# Labels of the counters, translated where shown
METRIC_LABELS = {
    QuotaMetric.STORAGE: _l("Speicher"),
    QuotaMetric.MEMBERS: _l("Mitglieder"),
    QuotaMetric.GROUPS: _l("Gruppen"),
    QuotaMetric.IMPORT_PAGES: _l("Importseiten im Monat"),
    QuotaMetric.VISION_PAGES: _l("Seiten der Bildanalyse im Monat"),
}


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


def limits_of_form(form: Mapping[str, Any]) -> dict[QuotaMetric, int | None]:
    """Reads the limit fields of the profile form.

    :param form: Submitted form, the limit fields carry the key of their counter.
    :return: Limit per counter as stored, ``None`` for an empty field.
    :raises InvalidLimitError: for a field that holds no usable number.
    """
    return {metric: parse_limit(str(form.get(metric.value, "")), metric) for metric in QuotaMetric}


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
    profile = QuotaProfile(name="")
    try:
        profiles.save_profile(
            db,
            profile,
            str(form.get("name", "")),
            limits_of_form(form),
            [str(key) for key in form.getlist("modules")],
        )
    except (InvalidLimitError, QuotaProfileError) as error:
        return render_list(request, user, db, str(error))
    db.commit()
    flash(request, _("Profil angelegt."))
    return redirect_to("/admin/quotas")


def render_edit(
    request: Request, user: AdminUser, profile: QuotaProfile, error: str | None
) -> HTMLResponse:
    """Renders the form of one profile.

    :param request: Current request.
    :param user: Logged-in app admin.
    :param profile: Profile to edit.
    :param error: Message shown above the form, the status is then 400.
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
            "error": error,
        },
        status_code=400 if error else 200,
    )


@router.get("/quotas/{profile_id}", response_class=HTMLResponse)
def profile_page(request: Request, user: AdminUser, profile: ProfileByPath) -> HTMLResponse:
    """Shows one profile for editing.

    :param request: Current request.
    :param user: Logged-in app admin.
    :param profile: Profile from the path.
    :return: Rendered form.
    """
    return render_edit(request, user, profile, None)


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
    if not str(form.get("name", "")).strip():
        return render_edit(request, user, profile, _(profiles.NAME_REQUIRED))
    try:
        profiles.save_profile(
            db,
            profile,
            str(form.get("name", "")),
            limits_of_form(form),
            [str(key) for key in form.getlist("modules")],
        )
    except InvalidLimitError as error:
        db.rollback()
        return render_list(request, user, db, str(error))
    except QuotaProfileError as error:
        return render_list(request, user, db, str(error))
    db.commit()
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
    profiles.delete_profile(db, profile)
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
    overrides: dict[QuotaMetric, int] = {}
    try:
        for metric in QuotaMetric:
            value = parse_limit(str(form.get(f"override_{metric.value}", "")), metric)
            if value is not None:
                overrides[metric] = value
        profiles.set_account_quota(db, account, profile, overrides)
    except InvalidLimitError as error:
        flash(request, str(error), "danger")
        return redirect_to(f"/admin/accounts/{account.id}")
    db.commit()
    flash(request, _("Kontingent gespeichert."))
    return redirect_to(f"/admin/accounts/{account.id}")
