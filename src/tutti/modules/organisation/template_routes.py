# SPDX-License-Identifier: AGPL-3.0-or-later
"""Web pages of the templates for recurring events (#448), below ``/g/{slug}/organisation``.

``/templates`` lists the templates of the group, creates an empty one and imports a JSON file
(checked like a form, ``blueprint_doc.read_file``). ``/templates/{id}`` shows a template with
relative days; its head and every package, task, milestone and checklist have a form of their own
(``/templates/{id}/<kind>/...``), each change checks the whole template (references, circles) and
keeps the ids of the rows. Export as JSON and deleting close the page. Everything here needs
``organisation.vorlagen``; making a project from a template, saving a project as template, copying
and shifting live in ``reuse_routes.py``. A template of another group answers 404.
"""

import uuid
from dataclasses import dataclass, replace
from typing import Annotated

from fastapi import APIRouter, Depends, File, Form, Path, Request, UploadFile, status
from fastapi.responses import HTMLResponse, Response

from tutti.access import GroupContext
from tutti.db import DbSession
from tutti.filestore import content_disposition
from tutti.flash import flash
from tutti.groups.routes import not_found, redirect_to
from tutti.i18n import _, _l
from tutti.models import PlanningTemplate, ProjectKind, TaskPriority
from tutti.modules.organisation.access import (
    WRITE,
    OrganisationTemplatesAccess,
)
from tutti.modules.organisation.blueprint import (
    Blueprint,
    ChecklistPlan,
    MilestonePlan,
    PackagePlan,
    TaskPlan,
    check_checklist,
    check_head,
    check_milestone,
    check_package,
    check_task,
    describe_offset,
    keep_origin,
    package_names,
    read_template,
)
from tutti.modules.organisation.blueprint_doc import MAX_FILE_BYTES, read_file, write_file
from tutti.modules.organisation.drinks import keep_drinks, shown_plan
from tutti.modules.organisation.plan_templates import (
    create_template,
    delete_template,
    edit_template,
    items_text,
    parse_items,
    template_in_group,
    template_rows,
)
from tutti.modules.organisation.seen_form import SeenForm, refuse_stale
from tutti.modules.organisation.service import (
    PROJECT_KIND_LABELS,
    TASK_PRIORITY_LABELS,
    PlanningError,
)
from tutti.modules.organisation.task_routes import _text, _time
from tutti.templating import templates as jinja

router = APIRouter(prefix="/g/{slug}/organisation", tags=["organisation"])

# The four kinds of entries of a template with their path segment and German names
ENTRY_KINDS = {
    "packages": (_l("Arbeitspaket"), _l("Arbeitspakete")),
    "tasks": (_l("Aufgabe"), _l("Aufgaben")),
    "milestones": (_l("Meilenstein"), _l("Meilensteine")),
    "checklists": (_l("Checkliste"), _l("Checklisten")),
}
# Fields of the blueprint that the entry form calls differently
FORM_FIELDS = {"title": "name", "ends": "due", "key": "name"}
OFFSET_HINT = _l(
    "Tage zum Veranstaltungstag: −42 ist sechs Wochen vorher, 0 der Tag selbst, 2 zwei Tage danach."
)


def templates_path(ctx: GroupContext) -> str:
    """Builds the path of the list of templates.

    :param ctx: Group context.
    :return: ``/g/<slug>/organisation/templates``.
    """
    return f"/g/{ctx.group.slug}/organisation/templates"


def template_path(ctx: GroupContext, template: PlanningTemplate) -> str:
    """Builds the path of a template page.

    :param ctx: Group context.
    :param template: The template.
    :return: ``/g/<slug>/organisation/templates/<id>``.
    """
    return f"{templates_path(ctx)}/{template.id}"


def get_template(
    template_id: uuid.UUID, ctx: OrganisationTemplatesAccess, db: DbSession
) -> PlanningTemplate:
    """Loads the template of the path from the group.

    :param template_id: Id from the path.
    :param ctx: Group context with ``organisation.vorlagen``.
    :param db: Database session of the request.
    :return: The template.
    :raises HTTPException: 404 for a template of another group.
    """
    try:
        return template_in_group(db, ctx.group, template_id)
    except LookupError:
        raise not_found() from None


TemplateByPath = Annotated[PlanningTemplate, Depends(get_template)]


def _int(value: str, field: str) -> int | None:
    """Reads a whole number of days.

    :param value: Text of the input, empty for none.
    :param field: Form field for the message.
    :return: The number, ``None`` when empty.
    :raises PlanningError: for a text that is no whole number.
    """
    text = value.strip().replace("−", "-")
    if not text:
        return None
    try:
        return int(text)
    except ValueError:
        raise PlanningError(_("Bitte eine ganze Zahl von Tagen eingeben."), field) from None


def _number(value: int | None) -> str:
    """Writes a number of days for an input.

    :param value: The number or ``None``.
    :return: Text, empty for none.
    """
    return "" if value is None else str(value)


def _errors(error: PlanningError) -> dict[str, str]:
    """Turns a refused value into the message at its field.

    :param error: The error of the service.
    :return: Message by field, ``name`` when it names none or a whole list of the template. The
        items of a checklist are one text, whichever of them is meant.
    """
    path = (error.field or "name").split(".")
    field = "items" if "items" in path else path[-1]
    return {"name" if field in ENTRY_KINDS else field: str(error)}


# --- List, new, import, export, delete ---------------------------------------------------------


def _render_list(
    request: Request, ctx: GroupContext, db: DbSession, import_error: str | None = None
) -> HTMLResponse:
    """Renders the list of templates with the import form.

    :param request: Current request.
    :param ctx: Group context with ``organisation.vorlagen``.
    :param db: Database session of the request.
    :param import_error: Message of a refused import file.
    :return: The page, status 400 with an error.
    """
    return jinja.TemplateResponse(
        request,
        "organisation/templates.html",
        {
            "ctx": ctx,
            "rows": template_rows(db, ctx.group),
            "base": templates_path(ctx),
            "kind_labels": {kind.value: label for kind, label in PROJECT_KIND_LABELS.items()},
            "can_write": ctx.can(WRITE),
            "import_error": import_error,
        },
        status_code=status.HTTP_400_BAD_REQUEST if import_error else status.HTTP_200_OK,
    )


@router.get("/templates", response_class=HTMLResponse)
def list_templates(
    request: Request, ctx: OrganisationTemplatesAccess, db: DbSession
) -> HTMLResponse:
    """Lists the templates of the group with the number of their entries.

    :param request: Current request.
    :param ctx: Group context with ``organisation.vorlagen``.
    :param db: Database session of the request.
    :return: The page.
    """
    return _render_list(request, ctx, db)


class HeadForm(SeenForm):
    """Fields of the head of a template, as text."""

    name: str = ""
    kind: str = ProjectKind.EVENT.value
    description: str = ""
    location: str = ""
    event_days: str = "1"
    starts: str = ""
    ends: str = ""
    lead_role: str = ""


def _head_of(form: HeadForm, plan: Blueprint) -> Blueprint:
    """Writes the sent head into a blueprint and checks it.

    :param form: The sent form.
    :param plan: The blueprint to change.
    :return: The changed blueprint.
    :raises PlanningError: for a value that breaks a rule.
    """
    try:
        kind = ProjectKind(form.kind)
    except ValueError:
        raise PlanningError(_("Bitte einen Eintrag der Liste wählen."), "kind") from None
    return check_head(
        replace(
            plan,
            name=form.name,
            kind=kind,
            description=form.description,
            location=form.location,
            event_days=_int(form.event_days, "event_days") if kind == ProjectKind.EVENT else None,
            starts=_int(form.starts, "starts"),
            ends=_int(form.ends, "ends"),
            lead_role=form.lead_role,
        )
    )


def _render_head(
    request: Request,
    ctx: GroupContext,
    form: HeadForm,
    template: PlanningTemplate | None = None,
    errors: dict[str, str] | None = None,
) -> HTMLResponse:
    """Renders the form of the head of a template.

    :param request: Current request.
    :param ctx: Group context with ``organisation.vorlagen``.
    :param form: Values to show.
    :param template: The template being changed, ``None`` for a new one.
    :param errors: Message by field.
    :return: The page, status 400 with errors.
    """
    return jinja.TemplateResponse(
        request,
        "organisation/template_form.html",
        {
            "ctx": ctx,
            "template": template,
            "values": form,
            "errors": errors or {},
            "kind_labels": {kind.value: label for kind, label in PROJECT_KIND_LABELS.items()},
            "action": template_path(ctx, template) if template else templates_path(ctx),
            "back": template_path(ctx, template) if template else templates_path(ctx),
            "offset_hint": OFFSET_HINT,
        },
        status_code=status.HTTP_400_BAD_REQUEST if errors else status.HTTP_200_OK,
    )


@router.get("/templates/new", response_class=HTMLResponse)
def new_template(request: Request, ctx: OrganisationTemplatesAccess) -> HTMLResponse:
    """Shows the empty form of a new template.

    :param request: Current request.
    :param ctx: Group context with ``organisation.vorlagen``.
    :return: The page.
    """
    return _render_head(request, ctx, HeadForm())


@router.post("/templates", response_model=None)
def create_template_route(
    request: Request,
    ctx: OrganisationTemplatesAccess,
    db: DbSession,
    form: Annotated[HeadForm, Form()],
) -> Response:
    """Creates an empty template and opens it.

    :param request: Current request.
    :param ctx: Group context with ``organisation.vorlagen``.
    :param db: Database session of the request.
    :param form: The sent form.
    :return: Redirect to the template, or the form with the error at its field.
    """
    try:
        template = create_template(db, ctx.group, _head_of(form, Blueprint(name="")))
    except PlanningError as error:
        db.rollback()
        return _render_head(request, ctx, form, errors=_errors(error))
    db.commit()
    flash(request, _("Vorlage „{name}“ angelegt.").format(name=template.name))
    return redirect_to(template_path(ctx, template))


@router.post("/templates/import", response_model=None)
def import_template(
    request: Request,
    ctx: OrganisationTemplatesAccess,
    db: DbSession,
    file: Annotated[UploadFile, File()],
) -> Response:
    """Imports a template from a JSON file, e.g. the export of another group or installation.

    :param request: Current request.
    :param ctx: Group context with ``organisation.vorlagen``.
    :param db: Database session of the request.
    :param file: The uploaded file.
    :return: Redirect to the new template, or the list with the reason the file was refused.
    """
    try:
        plan = keep_drinks(ctx, read_file(file.file.read(MAX_FILE_BYTES + 1)))
        template = create_template(db, ctx.group, plan)
    except PlanningError as error:
        db.rollback()
        return _render_list(request, ctx, db, str(error))
    db.commit()
    flash(request, _("Vorlage „{name}“ importiert.").format(name=template.name))
    return redirect_to(template_path(ctx, template))


@dataclass(frozen=True)
class TaskView:
    """A task of a template for its page.

    :param task: The task.
    :param waits_for: Names of what it waits for.
    """

    task: TaskPlan
    waits_for: list[str]


@router.get("/templates/{template_id}", response_class=HTMLResponse)
def show_template(
    request: Request, ctx: OrganisationTemplatesAccess, db: DbSession, template: TemplateByPath
) -> HTMLResponse:
    """Shows a template: head, packages, tasks, milestones and checklists with relative days.

    :param request: Current request.
    :param ctx: Group context with ``organisation.vorlagen``.
    :param db: Database session of the request.
    :param template: Template from the path.
    :return: The page.
    """
    plan = read_template(db, template)
    names = {each.key: each.title for each in plan.tasks} | {
        each.key: each.name for each in plan.milestones
    }
    return jinja.TemplateResponse(
        request,
        "organisation/template.html",
        {
            "ctx": ctx,
            "template": template,
            "plan": plan,
            "tasks": [
                TaskView(each, [names[key] for key in each.depends_on if key in names])
                for each in plan.tasks
            ],
            "milestone_waits": {
                each.key: [names[key] for key in each.depends_on if key in names]
                for each in plan.milestones
            },
            "package_names": package_names(plan),
            "base": template_path(ctx, template),
            "list_path": templates_path(ctx),
            "kind_labels": {kind.value: label for kind, label in PROJECT_KIND_LABELS.items()},
            "priority_labels": {key.value: label for key, label in TASK_PRIORITY_LABELS.items()},
            "describe": lambda offset: describe_offset(offset, plan.kind),
            "can_write": ctx.can(WRITE),
            "entry_kinds": ENTRY_KINDS,
        },
    )


def head_form_of(template: PlanningTemplate) -> HeadForm:
    """Fills the form with the values of the head of a template.

    :param template: The object.
    :return: The form.
    """
    return HeadForm(
        name=template.name,
        kind=template.kind.value,
        description=template.description or "",
        location=template.location or "",
        event_days=_number(template.event_days) or "1",
        starts=_number(template.starts_offset),
        ends=_number(template.ends_offset),
        lead_role=template.lead_role or "",
    )


@router.get("/templates/{template_id}/edit", response_class=HTMLResponse)
def edit_template_head(
    request: Request, ctx: OrganisationTemplatesAccess, template: TemplateByPath
) -> HTMLResponse:
    """Shows the form of the head of a template.

    :param request: Current request.
    :param ctx: Group context with ``organisation.vorlagen``.
    :param template: Template from the path.
    :return: The page.
    """
    form = head_form_of(template).stamped()
    return _render_head(request, ctx, form, template)


@router.post("/templates/{template_id}", response_model=None)
def update_template_head(
    request: Request,
    ctx: OrganisationTemplatesAccess,
    db: DbSession,
    template: TemplateByPath,
    form: Annotated[HeadForm, Form()],
) -> Response:
    """Saves the head of a template.

    :param request: Current request.
    :param ctx: Group context with ``organisation.vorlagen``.
    :param db: Database session of the request.
    :param template: Template from the path.
    :param form: The sent form.
    :return: Redirect to the template, or the form with the error at its field.
    """
    try:
        refuse_stale(db, ctx.group.id, form, lambda: head_form_of(template))
        edit_template(db, template, lambda plan: _head_of(form, plan))
    except PlanningError as error:
        db.rollback()
        return _render_head(request, ctx, form, get_template(template.id, ctx, db), _errors(error))
    db.commit()
    flash(request, _("Vorlage gespeichert."))
    return redirect_to(template_path(ctx, template))


@router.post("/templates/{template_id}/delete", response_model=None)
def delete_template_route(
    request: Request, ctx: OrganisationTemplatesAccess, db: DbSession, template: TemplateByPath
) -> Response:
    """Deletes a template; projects made from it stay.

    :param request: Current request.
    :param ctx: Group context with ``organisation.vorlagen``.
    :param db: Database session of the request.
    :param template: Template from the path.
    :return: Redirect to the list.
    """
    name = template.name
    delete_template(db, template)
    db.commit()
    flash(request, _("Vorlage „{name}“ gelöscht.").format(name=name))
    return redirect_to(templates_path(ctx))


@router.get("/templates/{template_id}/export.json", response_model=None)
def export_template(
    ctx: OrganisationTemplatesAccess, db: DbSession, template: TemplateByPath
) -> Response:
    """Downloads a template as JSON file for another group or installation.

    The drinks with their prices are only in it with ``organisation.kasse`` (#1005).

    :param ctx: Group context with ``organisation.vorlagen``.
    :param db: Database session of the request.
    :param template: Template from the path.
    :return: The file, without persons.
    """
    slug = "".join(char if char.isalnum() else "-" for char in template.name.lower()).strip("-")
    return Response(
        write_file(shown_plan(ctx, read_template(db, template))),
        media_type="application/json",
        headers={
            "Content-Disposition": content_disposition(
                "attachment", f"vorlage-{slug or 'export'}.json"
            )
        },
    )


# --- Entries of a template -----------------------------------------------------------------


class EntryForm(SeenForm):
    """Fields of every kind of entry, as text; each kind reads the ones it has."""

    name: str = ""
    description: str = ""
    package: str = ""
    role: str = ""
    starts: str = ""
    start_time: str = ""
    due: str = ""
    due_time: str = ""
    priority: str = TaskPriority.NORMAL.value
    depends_on: list[str] = []
    items: str = ""


def _entry_form(kind: str, entry: object) -> EntryForm:
    """Fills the form of an entry with its values.

    :param kind: Kind of the entry, a key of ``ENTRY_KINDS``.
    :param entry: The entry of the blueprint.
    :return: The form.
    """
    if isinstance(entry, PackagePlan):
        return EntryForm(
            name=entry.name,
            description=entry.description or "",
            role=entry.role or "",
            starts=_number(entry.starts),
            due=_number(entry.ends),
        )
    if isinstance(entry, TaskPlan):
        return EntryForm(
            name=entry.title,
            description=entry.description or "",
            package=entry.package or "",
            role=entry.role or "",
            starts=_number(entry.starts),
            start_time=_text(entry.start_time),
            due=_number(entry.due),
            due_time=_text(entry.due_time),
            priority=entry.priority.value,
            depends_on=list(entry.depends_on),
        )
    if isinstance(entry, MilestonePlan):
        return EntryForm(
            name=entry.name,
            package=entry.package or "",
            due=_number(entry.due),
            due_time=_text(entry.due_time),
            depends_on=list(entry.depends_on),
        )
    assert isinstance(entry, ChecklistPlan), kind
    return EntryForm(name=entry.name, package=entry.package or "", items=items_text(entry.items))


def _package_key(plan: Blueprint, value: str) -> str | None:
    """Checks the chosen work package of an entry.

    :param plan: The blueprint.
    :param value: Key sent, empty for none.
    :return: The key, ``None`` for none.
    :raises PlanningError: for a package the template does not have.
    """
    if not value:
        return None
    if value not in {each.key for each in plan.packages}:
        raise PlanningError(_("Bitte ein Arbeitspaket der Liste wählen."), "package")
    return value


def _entry_of(kind: str, form: EntryForm, plan: Blueprint, key: str) -> object:
    """Builds and checks an entry from its form.

    :param kind: Kind of the entry.
    :param form: The sent form.
    :param plan: The blueprint, for packages and dependencies.
    :param key: Key of the entry.
    :return: The checked entry.
    :raises PlanningError: for a value that breaks a rule, at its field.
    """
    waiting = [
        value
        for value in dict.fromkeys(form.depends_on)
        if value in {each.key for each in [*plan.tasks, *plan.milestones]} and value != key
    ]
    if kind == "packages":
        return check_package(
            PackagePlan(
                key=key,
                name=form.name,
                description=form.description,
                role=form.role,
                starts=_int(form.starts, "starts"),
                ends=_int(form.due, "due"),
            )
        )
    if kind == "tasks":
        try:
            priority = TaskPriority(form.priority)
        except ValueError:
            raise PlanningError(_("Bitte einen Eintrag der Liste wählen."), "priority") from None
        return check_task(
            TaskPlan(
                key=key,
                title=form.name,
                package=_package_key(plan, form.package),
                description=form.description,
                role=form.role,
                starts=_int(form.starts, "starts"),
                start_time=_time(form.start_time, "start_time"),
                due=_int(form.due, "due"),
                due_time=_time(form.due_time, "due_time"),
                priority=priority,
                depends_on=waiting,
            )
        )
    if kind == "milestones":
        due = _int(form.due, "due")
        if due is None:
            raise PlanningError(_("Der Tag fehlt."), "due")
        return check_milestone(
            MilestonePlan(
                key=key,
                name=form.name,
                due=due,
                due_time=_time(form.due_time, "due_time"),
                package=_package_key(plan, form.package),
                depends_on=waiting,
            )
        )
    return check_checklist(
        ChecklistPlan(
            key=key,
            name=form.name,
            package=_package_key(plan, form.package),
            items=parse_items(form.items),
        )
    )


def _entries(plan: Blueprint, kind: str) -> list:  # type: ignore[type-arg]
    """Gives the list of a blueprint that holds one kind of entry.

    :param plan: The blueprint.
    :param kind: Kind of the entries.
    :return: The list itself, changes go into the blueprint.
    """
    return {
        "packages": plan.packages,
        "tasks": plan.tasks,
        "milestones": plan.milestones,
        "checklists": plan.checklists,
    }[kind]


def _render_entry(
    request: Request,
    ctx: GroupContext,
    template: PlanningTemplate,
    plan: Blueprint,
    kind: str,
    form: EntryForm,
    key: str | None = None,
    errors: dict[str, str] | None = None,
) -> HTMLResponse:
    """Renders the form of an entry of a template.

    :param request: Current request.
    :param ctx: Group context with ``organisation.vorlagen``.
    :param template: The template.
    :param plan: Its blueprint.
    :param kind: Kind of the entry.
    :param form: Values to show.
    :param key: Key of the entry being changed, ``None`` for a new one.
    :param errors: Message by field.
    :return: The page, status 400 with errors.
    """
    base = template_path(ctx, template)
    choices = [
        (each.key, _("Aufgabe: {title}").format(title=each.title))
        for each in plan.tasks
        if each.key != key
    ] + [
        (each.key, _("Meilenstein: {name}").format(name=each.name))
        for each in plan.milestones
        if each.key != key
    ]
    return jinja.TemplateResponse(
        request,
        "organisation/template_entry_form.html",
        {
            "ctx": ctx,
            "template": template,
            "kind": kind,
            "label": ENTRY_KINDS[kind][0],
            "key": key,
            "values": form,
            "errors": errors or {},
            "packages": plan.packages,
            "dependency_choices": choices,
            "priority_labels": {item.value: label for item, label in TASK_PRIORITY_LABELS.items()},
            "action": f"{base}/{kind}/{key}" if key else f"{base}/{kind}",
            # The page of an entry has the address its form is sent to
            "stored_url": f"{base}/{kind}/{key}",
            "back": base,
            "offset_hint": OFFSET_HINT,
        },
        status_code=status.HTTP_400_BAD_REQUEST if errors else status.HTTP_200_OK,
    )


def _find(plan: Blueprint, kind: str, key: uuid.UUID) -> object:
    """Finds an entry of a template by its id.

    :param plan: The blueprint of the template.
    :param kind: Kind of the entry.
    :param key: Id from the path.
    :return: The entry.
    :raises HTTPException: 404 for an id the template does not have.
    """
    for entry in _entries(plan, kind):
        if entry.key == str(key):
            return entry
    raise not_found()


def _save_entry(
    request: Request,
    ctx: GroupContext,
    db: DbSession,
    template: PlanningTemplate,
    kind: str,
    form: EntryForm,
    key: str | None,
) -> Response:
    """Adds or changes an entry of a template and checks the whole template.

    :param request: Current request.
    :param ctx: Group context with ``organisation.vorlagen``.
    :param db: Database session of the request.
    :param template: The template.
    :param kind: Kind of the entry.
    :param form: The sent form.
    :param key: Key of the entry being changed, ``None`` for a new one.
    :return: Redirect to the template, or the form with the error at its field.
    """
    new_key = key or str(uuid.uuid4())

    def change(plan: Blueprint) -> Blueprint:
        """Puts the entry into the blueprint.

        :param plan: The blueprint.
        :return: The changed blueprint.
        """
        entries = _entries(plan, kind)
        entry = _entry_of(kind, form, plan, new_key)
        for index, existing in enumerate(entries):
            if existing.key == new_key:
                # Where feedback put the entry (#620) is not part of the form, it stays
                entries[index] = keep_origin(existing, entry)
                break
        else:
            entries.append(entry)
        return plan

    def stored() -> EntryForm:
        """Fills the form with the entry as it is stored now.

        :return: The form.
        :raises HTTPException: 404 when the entry was deleted meanwhile.
        """
        plan = read_template(db, template)
        return _entry_form(kind, _find(plan, kind, uuid.UUID(new_key)))

    try:
        if key:
            refuse_stale(db, ctx.group.id, form, stored)
        edit_template(db, template, change)
    except PlanningError as error:
        db.rollback()
        template = get_template(template.id, ctx, db)
        # The service names some fields as the blueprint does, the form as the page shows them
        errors = {FORM_FIELDS.get(field, field): text for field, text in _errors(error).items()}
        return _render_entry(
            request, ctx, template, read_template(db, template), kind, form, key, errors
        )
    db.commit()
    flash(request, _("{label} gespeichert.").format(label=ENTRY_KINDS[kind][0]))
    return redirect_to(f"{template_path(ctx, template)}#{kind}")


def _delete_entry(
    request: Request,
    ctx: GroupContext,
    db: DbSession,
    template: PlanningTemplate,
    kind: str,
    key: uuid.UUID,
) -> Response:
    """Deletes an entry of a template; what pointed at it loses the reference.

    :param request: Current request.
    :param ctx: Group context with ``organisation.vorlagen``.
    :param db: Database session of the request.
    :param template: The template.
    :param kind: Kind of the entry.
    :param key: Id from the path.
    :return: Redirect to the template.
    :raises HTTPException: 404 for an id the template does not have.
    """
    target = str(key)

    def change(plan: Blueprint) -> Blueprint:
        """Removes the entry and every reference to it.

        :param plan: The blueprint.
        :return: The changed blueprint.
        """
        entries = _entries(plan, kind)
        _find(plan, kind, key)
        entries[:] = [each for each in entries if each.key != target]
        for entry in [*plan.tasks, *plan.milestones, *plan.checklists]:
            if entry.package == target:
                entry.package = None
            if hasattr(entry, "depends_on"):
                entry.depends_on = [each for each in entry.depends_on if each != target]
        return plan

    edit_template(db, template, change)
    db.commit()
    flash(request, _("{label} gelöscht.").format(label=ENTRY_KINDS[kind][0]))
    return redirect_to(f"{template_path(ctx, template)}#{kind}")


def _register_entry_routes(kind: str, parameter: str) -> None:
    """Adds the routes to create, show, change and delete one kind of entry of a template.

    :param kind: Kind of the entry and path segment, a key of ``ENTRY_KINDS``.
    :param parameter: Name of the path parameter of one entry, unique across the app so the
        route sweep can give it an object of its own.
    """
    label = ENTRY_KINDS[kind][0]

    def new_entry(
        request: Request, ctx: OrganisationTemplatesAccess, db: DbSession, template: TemplateByPath
    ) -> HTMLResponse:
        """Shows the empty form of a new entry."""
        return _render_entry(request, ctx, template, read_template(db, template), kind, EntryForm())

    def create_entry(
        request: Request,
        ctx: OrganisationTemplatesAccess,
        db: DbSession,
        template: TemplateByPath,
        form: Annotated[EntryForm, Form()],
    ) -> Response:
        """Adds an entry to the template."""
        return _save_entry(request, ctx, db, template, kind, form, None)

    def show_entry(
        request: Request,
        ctx: OrganisationTemplatesAccess,
        db: DbSession,
        template: TemplateByPath,
        entry_id: Annotated[uuid.UUID, Path(alias=parameter)],
    ) -> HTMLResponse:
        """Shows the form of an entry with its values."""
        plan = read_template(db, template)
        entry = _find(plan, kind, entry_id)
        form = _entry_form(kind, entry).stamped()
        return _render_entry(request, ctx, template, plan, kind, form, str(entry_id))

    def update_entry(
        request: Request,
        ctx: OrganisationTemplatesAccess,
        db: DbSession,
        template: TemplateByPath,
        entry_id: Annotated[uuid.UUID, Path(alias=parameter)],
        form: Annotated[EntryForm, Form()],
    ) -> Response:
        """Saves an entry of the template."""
        _find(read_template(db, template), kind, entry_id)
        return _save_entry(request, ctx, db, template, kind, form, str(entry_id))

    def delete_entry(
        request: Request,
        ctx: OrganisationTemplatesAccess,
        db: DbSession,
        template: TemplateByPath,
        entry_id: Annotated[uuid.UUID, Path(alias=parameter)],
    ) -> Response:
        """Deletes an entry of the template."""
        return _delete_entry(request, ctx, db, template, kind, entry_id)

    for function, verb in (
        (new_entry, "Shows the empty form of a new"),
        (create_entry, "Adds a new"),
        (show_entry, "Shows the form of an existing"),
        (update_entry, "Saves an existing"),
        (delete_entry, "Deletes an existing"),
    ):
        function.__doc__ = (
            f"{verb} entry of the kind {label} of a template (#448).\n\n"
            f"The path parameter ``{parameter}`` names an existing entry; an id another template "
            "has answers 404."
        )
        function.__name__ = f"{function.__name__}_{kind}"
    prefix = f"/templates/{{template_id}}/{kind}"
    router.add_api_route(f"{prefix}/new", new_entry, methods=["GET"], response_class=HTMLResponse)
    router.add_api_route(prefix, create_entry, methods=["POST"], response_model=None)
    router.add_api_route(
        f"{prefix}/{{{parameter}}}", show_entry, methods=["GET"], response_class=HTMLResponse
    )
    router.add_api_route(
        f"{prefix}/{{{parameter}}}", update_entry, methods=["POST"], response_model=None
    )
    router.add_api_route(
        f"{prefix}/{{{parameter}}}/delete", delete_entry, methods=["POST"], response_model=None
    )


_register_entry_routes("packages", "template_package_id")
_register_entry_routes("tasks", "template_task_id")
_register_entry_routes("milestones", "template_milestone_id")
_register_entry_routes("checklists", "template_checklist_id")
