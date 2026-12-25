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
from starlette.datastructures import FormData

from tutti.access import AdminUser
from tutti.db import DbSession
from tutti.flash import flash
from tutti.forms import SubmittedForm, errors_at
from tutti.groups.routes import not_found, redirect_to
from tutti.i18n import _, _l
from tutti.input_limits import InputLimitError
from tutti.models import QuotaMetric, QuotaProfile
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
    return {
        metric: parse_limit(str(form.get(metric.value, "")), metric, metric.value)
        for metric in QuotaMetric
    }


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
    request: Request,
    user: AdminUser,
    db: DbSession,
    errors: dict[str, str] | None = None,
    typed: FormData | None = None,
) -> HTMLResponse:
    """Renders the profile list with the form for a new profile.

    :param request: Current request.
    :param user: Logged-in app admin.
    :param db: Database session of the request.
    :param errors: Messages by field (``errors_at``), the status is then 400.
    :param typed: The refused form; what it had in its fields stays there.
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
            "errors": errors,
            "typed": typed,
        },
        status_code=400 if errors else 200,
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
def add_profile(request: Request, user: AdminUser, db: DbSession, form: SubmittedForm) -> Response:
    """Creates a quota profile.

    :param request: Current request.
    :param user: Logged-in app admin.
    :param db: Database session of the request.
    :param form: The form.
    :return: Redirect to the list, or the list with an error.
    """
    profile = QuotaProfile(name="")
    try:
        profiles.save_profile(
            db,
            profile,
            str(form.get("name", "")),
            limits_of_form(form),
            [str(key) for key in form.getlist("modules")],
        )
    except (InvalidLimitError, QuotaProfileError, InputLimitError) as error:
        return render_list(request, user, db, errors_at(error), form)
    db.commit()
    flash(request, _("Profil angelegt."))
    return redirect_to("/admin/quotas")


def render_edit(
    request: Request,
    user: AdminUser,
    profile: QuotaProfile,
    errors: dict[str, str] | None,
    typed: FormData | None = None,
) -> HTMLResponse:
    """Renders the form of one profile.

    :param request: Current request.
    :param user: Logged-in app admin.
    :param profile: Profile to edit.
    :param errors: Messages by field (``errors_at``), the status is then 400.
    :param typed: The refused form; what it had in its fields stays there.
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
            "errors": errors,
            "typed": typed,
        },
        status_code=400 if errors else 200,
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
def save_profile(
    request: Request,
    user: AdminUser,
    profile: ProfileByPath,
    db: DbSession,
    form: SubmittedForm,
) -> Response:
    """Saves a profile; accounts that use it get the new limits at once.

    :param request: Current request.
    :param user: Logged-in app admin.
    :param profile: Profile from the path.
    :param db: Database session of the request.
    :param form: The form.
    :return: Redirect to the list, or the form with an error.
    """
    if not str(form.get("name", "")).strip():
        return render_edit(request, user, profile, {"name": _(profiles.NAME_REQUIRED)}, form)
    try:
        profiles.save_profile(
            db,
            profile,
            str(form.get("name", "")),
            limits_of_form(form),
            [str(key) for key in form.getlist("modules")],
        )
    except (InvalidLimitError, QuotaProfileError, InputLimitError) as error:
        db.rollback()
        return render_edit(request, user, profile, errors_at(error), form)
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
