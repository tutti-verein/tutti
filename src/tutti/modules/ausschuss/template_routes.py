# SPDX-License-Identifier: AGPL-3.0-or-later
"""Setup pages of the meeting templates (#593), below ``/g/{slug}/committee/templates``.

``/templates`` lists the templates (mark the default, copy, delete, create). ``/templates/{id}``
edits one: title, place and times, and the rubrics in order, each with building blocks and a text
preset; rubrics are added, changed, removed and moved there. Every change of the rubrics writes
the whole list through ``templates.update_template`` so the history records it once. Everything
needs ``ausschuss.vorlagen`` (403 without); a template or rubric of another group answers 404.
"""

import uuid
from dataclasses import replace
from typing import Annotated

from fastapi import APIRouter, Depends, Form, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from pydantic import BaseModel
from sqlalchemy.orm import Session

from tutti.access import GroupContext
from tutti.db import DbSession
from tutti.flash import flash
from tutti.groups.routes import not_found, redirect_to
from tutti.history.service import add_correction, history_kind_for
from tutti.history.views import render_history
from tutti.i18n import _, _l
from tutti.models import CommitteeTemplate
from tutti.modules.ausschuss.access import CommitteeTemplatesAccess
from tutti.modules.ausschuss.common import CommitteeError
from tutti.modules.ausschuss.history import TEMPLATE_KIND
from tutti.modules.ausschuss.loading import rubric_in_group, template_in_group
from tutti.modules.ausschuss.quorum_views import SHARE_CHOICES, share_choice
from tutti.modules.ausschuss.rubrics import rubrics_of
from tutti.modules.ausschuss.setup_forms import (
    committee_path,
    moved,
    parse_time,
    parse_uuid,
    refuse,
)
from tutti.modules.ausschuss.snapshot import BLOCK_APPOINTMENTS, BLOCK_BIRTHDAYS
from tutti.modules.ausschuss.templates import (
    SectionValues,
    TemplateValues,
    copy_template,
    create_template,
    delete_template,
    template_sections,
    templates_of,
    update_template,
)
from tutti.templating import templates

router = APIRouter(prefix="/g/{slug}/committee", tags=["committee"])

# Building blocks of a rubric with the names the forms show
BLOCK_LABELS = {
    BLOCK_APPOINTMENTS: _l("Termine und Einladungen"),
    BLOCK_BIRTHDAYS: _l("Geburtstage"),
}


class TemplateForm(BaseModel):
    """Fields of a template, as text; ``is_default`` is ``1`` when the box is ticked."""

    name: str = ""
    title: str = ""
    location: str = ""
    starts_at: str = ""
    ends_at: str = ""
    is_default: str = ""


class SectionForm(BaseModel):
    """Fields of a rubric in a template."""

    rubric: str = ""
    blocks: list[str] = []
    preset: str = ""


class MoveForm(BaseModel):
    """The direction to move an entry: ``up`` or ``down``."""

    direction: str = ""


def templates_page(ctx: GroupContext) -> str:
    """Builds the path of the list of templates.

    :param ctx: Group context.
    :return: ``/g/<slug>/committee/templates``.
    """
    return committee_path(ctx, "/templates")


def template_page(ctx: GroupContext, template: CommitteeTemplate) -> str:
    """Builds the path of the page of one template.

    :param ctx: Group context.
    :param template: The template.
    :return: ``/g/<slug>/committee/templates/<id>``.
    """
    return f"{templates_page(ctx)}/{template.id}"


def get_template(
    committee_template_id: uuid.UUID, ctx: CommitteeTemplatesAccess, db: DbSession
) -> CommitteeTemplate:
    """Loads the template of the path from the group.

    :param committee_template_id: Id from the path.
    :param ctx: Group context with ``ausschuss.vorlagen``.
    :param db: Database session of the request.
    :return: The template.
    :raises HTTPException: 404 for a template of another group.
    """
    try:
        return template_in_group(db, ctx.group, committee_template_id)
    except LookupError:
        raise not_found() from None


TemplateByPath = Annotated[CommitteeTemplate, Depends(get_template)]


def head_values(form: TemplateForm, *, default: bool | None = None) -> TemplateValues:
    """Reads the head of a template from the sent form; the rubrics stay as they are.

    :param form: The sent form.
    :param default: Overrides the box of the form.
    :return: Values with ``sections=None``.
    :raises CommitteeError: for a time that cannot be read.
    """
    return TemplateValues(
        name=form.name,
        title=form.title,
        location=form.location,
        starts_at=parse_time(form.starts_at, "starts_at"),
        ends_at=parse_time(form.ends_at, "ends_at"),
        is_default=form.is_default == "1" if default is None else default,
    )


def current_values(
    db: Session, template: CommitteeTemplate, sections: list[SectionValues]
) -> TemplateValues:
    """Takes the values a template has now, with a new list of rubrics.

    :param db: Database session.
    :param template: The template.
    :param sections: The rubrics to write.
    :return: Values that change nothing but the rubrics.
    """
    return TemplateValues(
        name=template.name,
        title=template.title,
        location=template.location,
        starts_at=template.starts_at,
        ends_at=template.ends_at,
        is_default=template.is_default,
        sections=sections,
    )


def section_values(db: Session, template: CommitteeTemplate) -> list[SectionValues]:
    """Describes the rubrics of a template as the service takes them.

    :param db: Database session.
    :param template: The template.
    :return: One entry per rubric in order.
    """
    return [
        SectionValues(rubric.id, tuple(section.blocks), section.preset)
        for section, rubric in template_sections(db, template)
    ]


def save_sections(
    request: Request,
    ctx: GroupContext,
    db: Session,
    template: CommitteeTemplate,
    sections: list[SectionValues],
    message: str,
) -> RedirectResponse:
    """Writes a new list of rubrics and answers with a toast and the page of the template.

    :param request: Current request.
    :param ctx: Group context.
    :param db: Database session of the request.
    :param template: The template.
    :param sections: The rubrics to write.
    :param message: Toast after success.
    :return: Redirect to the template.
    """
    try:
        update_template(db, ctx.group, template, current_values(db, template, sections))
    except CommitteeError as error:
        db.rollback()
        # The dialogs are about one rubric, so the place in the list does not matter there
        if error.field is not None:
            error.field = error.field.rpartition(".")[2]
        return refuse(request, error, template_page(ctx, template), {"rubric_id": "rubric"})
    db.commit()
    flash(request, message)
    return redirect_to(template_page(ctx, template))


@router.get("/templates", response_class=HTMLResponse)
def list_templates(request: Request, ctx: CommitteeTemplatesAccess, db: DbSession) -> HTMLResponse:
    """Lists the templates with the number of their rubrics.

    :param request: Current request.
    :param ctx: Group context with ``ausschuss.vorlagen``.
    :param db: Database session of the request.
    :return: The page.
    """
    rows = [(item, len(template_sections(db, item))) for item in templates_of(db, ctx.group)]
    return templates.TemplateResponse(
        request,
        "ausschuss/templates.html",
        {
            "ctx": ctx,
            "rows": rows,
            "base": templates_page(ctx),
            "committee_base": committee_path(ctx),
        },
    )


@router.post("/templates", response_model=None)
def create_template_route(
    request: Request,
    ctx: CommitteeTemplatesAccess,
    db: DbSession,
    form: Annotated[TemplateForm, Form()],
) -> RedirectResponse:
    """Creates a template without rubrics; its page follows to add them.

    :param request: Current request.
    :param ctx: Group context with ``ausschuss.vorlagen``.
    :param db: Database session of the request.
    :param form: The sent form.
    :return: Redirect to the new template, or back to the list with a toast.
    """
    try:
        template = create_template(db, ctx.group, head_values(form))
    except CommitteeError as error:
        db.rollback()
        return refuse(request, error, templates_page(ctx))
    db.commit()
    flash(request, _("Vorlage „{name}“ angelegt.").format(name=template.name))
    return redirect_to(template_page(ctx, template))


@router.get("/templates/{committee_template_id}", response_class=HTMLResponse)
def show_template(
    request: Request, ctx: CommitteeTemplatesAccess, db: DbSession, template: TemplateByPath
) -> HTMLResponse:
    """Shows a template with its rubrics in order.

    :param request: Current request.
    :param ctx: Group context with ``ausschuss.vorlagen``.
    :param db: Database session of the request.
    :param template: Template from the path.
    :return: The page.
    """
    sections = template_sections(db, template)
    listed = {rubric.id for _section, rubric in sections}
    return templates.TemplateResponse(
        request,
        "ausschuss/template.html",
        {
            "ctx": ctx,
            "template": template,
            "sections": sections,
            "free_rubrics": [
                rubric
                for rubric in rubrics_of(db, ctx.group, include_archived=False)
                if rubric.id not in listed
            ],
            "block_labels": BLOCK_LABELS,
            "share_choices": SHARE_CHOICES,
            "share_choice": share_choice(template.quorum_numerator, template.quorum_denominator),
            "base": templates_page(ctx),
            "page": template_page(ctx, template),
            "history_url": f"{template_page(ctx, template)}/history",
        },
    )


@router.get("/templates/{committee_template_id}/history", response_class=HTMLResponse)
def template_history(
    request: Request,
    ctx: CommitteeTemplatesAccess,
    db: DbSession,
    template: TemplateByPath,
    event: Annotated[str | None, Query(max_length=32)] = None,
    page: Annotated[int, Query(ge=1, le=10000)] = 1,
    per_page: Annotated[str, Query(max_length=8)] = "",
) -> Response:
    """Returns the part "Verlauf" of a template, newest first.

    :param request: Current request.
    :param ctx: Group context with ``ausschuss.vorlagen``.
    :param db: Database session of the request.
    :param template: Template from the path.
    :param event: Only this event.
    :param page: Page from 1.
    :param per_page: Events per page, one of ``history.views.WEB_PAGE_SIZES``.
    :return: Rendered part.
    """
    return render_history(
        request,
        db,
        ctx,
        history_kind_for(ctx, TEMPLATE_KIND),
        template.id,
        url=f"{template_page(ctx, template)}/history",
        event=event,
        page=page,
        per_page=per_page,
    )


@router.post("/templates/{committee_template_id}/history", response_model=None)
def add_template_correction(
    request: Request,
    ctx: CommitteeTemplatesAccess,
    db: DbSession,
    template: TemplateByPath,
    note: Annotated[str, Form(max_length=2000)],
) -> RedirectResponse:
    """Adds a correction to the history of a template; blank notes are ignored.

    :param request: Current request.
    :param ctx: Group context with ``ausschuss.vorlagen``.
    :param db: Database session of the request.
    :param template: Template from the path.
    :param note: Text of the correction.
    :return: Redirect to the page of the template.
    """
    kind = history_kind_for(ctx, TEMPLATE_KIND, write=True)
    if note.strip():
        add_correction(db, ctx, kind, template.id, note.strip())
        db.commit()
        flash(request, _("Korrektur eingetragen."))
    return redirect_to(f"{template_page(ctx, template)}#verlauf")


@router.post("/templates/{committee_template_id}", response_model=None)
def update_template_route(
    request: Request,
    ctx: CommitteeTemplatesAccess,
    db: DbSession,
    template: TemplateByPath,
    form: Annotated[TemplateForm, Form()],
) -> RedirectResponse:
    """Changes title, place, times and the default mark; the rubrics stay.

    :param request: Current request.
    :param ctx: Group context with ``ausschuss.vorlagen``.
    :param db: Database session of the request.
    :param template: Template from the path.
    :param form: The sent form.
    :return: Redirect to the template, with a toast.
    """
    try:
        update_template(db, ctx.group, template, head_values(form))
    except CommitteeError as error:
        db.rollback()
        return refuse(request, error, template_page(ctx, template))
    db.commit()
    flash(request, _("Vorlage gespeichert."))
    return redirect_to(template_page(ctx, template))


@router.post("/templates/{committee_template_id}/default", response_model=None)
def make_default_route(
    request: Request, ctx: CommitteeTemplatesAccess, db: DbSession, template: TemplateByPath
) -> RedirectResponse:
    """Marks a template as the default of the group.

    :param request: Current request.
    :param ctx: Group context with ``ausschuss.vorlagen``.
    :param db: Database session of the request.
    :param template: Template from the path.
    :return: Redirect to the list, with a toast.
    """
    update_template(
        db,
        ctx.group,
        template,
        replace(current_values(db, template, []), sections=None, is_default=True),
    )
    db.commit()
    flash(request, _("„{name}“ ist jetzt die Standardvorlage.").format(name=template.name))
    return redirect_to(templates_page(ctx))


@router.post("/templates/{committee_template_id}/copy", response_model=None)
def copy_template_route(
    request: Request, ctx: CommitteeTemplatesAccess, db: DbSession, template: TemplateByPath
) -> RedirectResponse:
    """Copies a template with its rubrics; the copy is never the default.

    :param request: Current request.
    :param ctx: Group context with ``ausschuss.vorlagen``.
    :param db: Database session of the request.
    :param template: Template from the path.
    :return: Redirect to the copy, or back to the list with a toast.
    """
    try:
        copy = copy_template(db, ctx.group, template)
    except CommitteeError as error:
        db.rollback()
        return refuse(request, error, templates_page(ctx))
    db.commit()
    flash(request, _("Vorlage kopiert."))
    return redirect_to(template_page(ctx, copy))


@router.post("/templates/{committee_template_id}/delete", response_model=None)
def delete_template_route(
    request: Request, ctx: CommitteeTemplatesAccess, db: DbSession, template: TemplateByPath
) -> RedirectResponse:
    """Deletes a template; meetings made from it stay.

    :param request: Current request.
    :param ctx: Group context with ``ausschuss.vorlagen``.
    :param db: Database session of the request.
    :param template: Template from the path.
    :return: Redirect to the list, with a toast.
    """
    name = template.name
    delete_template(db, template)
    db.commit()
    flash(request, _("Vorlage „{name}“ gelöscht.").format(name=name))
    return redirect_to(templates_page(ctx))


@router.post("/templates/{committee_template_id}/sections", response_model=None)
def add_section_route(
    request: Request,
    ctx: CommitteeTemplatesAccess,
    db: DbSession,
    template: TemplateByPath,
    form: Annotated[SectionForm, Form()],
) -> RedirectResponse:
    """Adds a rubric at the end of the template.

    :param request: Current request.
    :param ctx: Group context with ``ausschuss.vorlagen``.
    :param db: Database session of the request.
    :param template: Template from the path.
    :param form: The chosen rubric with blocks and preset.
    :return: Redirect to the template, with a toast.
    """
    try:
        rubric_id = parse_uuid(form.rubric, "rubric", _("Bitte eine Rubrik wählen."))
        if rubric_id is None:
            raise CommitteeError(_("Bitte eine Rubrik wählen."), "rubric")
        rubric = rubric_in_group(db, ctx.group, rubric_id)
    except CommitteeError as error:
        return refuse(request, error, template_page(ctx, template))
    except LookupError:
        raise not_found() from None
    sections = [*section_values(db, template), SectionValues(rubric.id, form.blocks, form.preset)]
    return save_sections(
        request,
        ctx,
        db,
        template,
        sections,
        _("Rubrik „{name}“ hinzugefügt.").format(name=rubric.name),
    )


def _replaced(
    sections: list[SectionValues], rubric_id: uuid.UUID, new: SectionValues | None
) -> list[SectionValues]:
    """Swaps one rubric of the list for a changed entry, or drops it.

    :param sections: The rubrics now.
    :param rubric_id: The rubric to change.
    :param new: Its new values, ``None`` removes it.
    :return: The new list.
    """
    result: list[SectionValues] = []
    for section in sections:
        if section.rubric_id != rubric_id:
            result.append(section)
        elif new is not None:
            result.append(new)
    return result


def _listed(db: Session, template: CommitteeTemplate, rubric_id: uuid.UUID) -> list[SectionValues]:
    """Lists the rubrics of a template and checks that the rubric of the path is one of them.

    :param db: Database session.
    :param template: The template.
    :param rubric_id: Rubric from the path.
    :return: The rubrics now.
    :raises HTTPException: 404 when the template does not list the rubric.
    """
    sections = section_values(db, template)
    if all(section.rubric_id != rubric_id for section in sections):
        raise not_found()
    return sections


@router.post("/templates/{committee_template_id}/sections/{rubric_id}", response_model=None)
def change_section_route(
    request: Request,
    ctx: CommitteeTemplatesAccess,
    db: DbSession,
    template: TemplateByPath,
    rubric_id: uuid.UUID,
    form: Annotated[SectionForm, Form()],
) -> RedirectResponse:
    """Changes the blocks and the preset of a rubric of the template.

    :param request: Current request.
    :param ctx: Group context with ``ausschuss.vorlagen``.
    :param db: Database session of the request.
    :param template: Template from the path.
    :param rubric_id: Rubric from the path, one the template lists.
    :param form: The new blocks and preset.
    :return: Redirect to the template, with a toast.
    """
    sections = _listed(db, template, rubric_id)
    changed = _replaced(sections, rubric_id, SectionValues(rubric_id, form.blocks, form.preset))
    return save_sections(request, ctx, db, template, changed, _("Rubrik gespeichert."))


@router.post("/templates/{committee_template_id}/sections/{rubric_id}/move", response_model=None)
def move_section_route(
    request: Request,
    ctx: CommitteeTemplatesAccess,
    db: DbSession,
    template: TemplateByPath,
    rubric_id: uuid.UUID,
    form: Annotated[MoveForm, Form()],
) -> RedirectResponse:
    """Moves a rubric of the template one place up or down.

    :param request: Current request.
    :param ctx: Group context with ``ausschuss.vorlagen``.
    :param db: Database session of the request.
    :param template: Template from the path.
    :param rubric_id: Rubric from the path, one the template lists.
    :param form: The direction.
    :return: Redirect to the template.
    """
    sections = _listed(db, template, rubric_id)
    by_id = {section.rubric_id: section for section in sections}
    order = moved([section.rubric_id for section in sections], rubric_id, form.direction)
    try:
        update_template(
            db, ctx.group, template, current_values(db, template, [by_id[each] for each in order])
        )
    except CommitteeError as error:
        db.rollback()
        return refuse(request, error, template_page(ctx, template))
    db.commit()
    return redirect_to(f"{template_page(ctx, template)}#section-{rubric_id}")


@router.post("/templates/{committee_template_id}/sections/{rubric_id}/delete", response_model=None)
def remove_section_route(
    request: Request,
    ctx: CommitteeTemplatesAccess,
    db: DbSession,
    template: TemplateByPath,
    rubric_id: uuid.UUID,
) -> RedirectResponse:
    """Takes a rubric out of the template; the rubric itself stays.

    :param request: Current request.
    :param ctx: Group context with ``ausschuss.vorlagen``.
    :param db: Database session of the request.
    :param template: Template from the path.
    :param rubric_id: Rubric from the path, one the template lists.
    :return: Redirect to the template, with a toast.
    """
    sections = _listed(db, template, rubric_id)
    return save_sections(
        request, ctx, db, template, _replaced(sections, rubric_id, None), _("Rubrik entfernt.")
    )
