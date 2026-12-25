# SPDX-License-Identifier: AGPL-3.0-or-later
"""A template as JSON document (#448): the file of export and import and the body of the API.

The document is the ``Blueprint`` of ``blueprint.py`` written out: days as offsets to the anchor
day, times as ``HH:MM``, responsible people only as functions, entries linked by keys of the
document (``key``, ``package``, ``depends_on``). ``format`` and ``version`` name the shape, so a
later version can still read old files. The same document moves a template to another group or
another installation; ids of this database never leave it as keys of meaning.

Reading a document checks it twice, as a form would: Pydantic checks types and lengths, then
``blueprint.check_blueprint`` the rules (offsets, quarter hours, references, cycles). Both
problems come back as ``PlanningError`` with a German message.

Tasks and checklist items may carry ``origin``, the name of the project whose feedback added or
changed them (#620); it travels with the file so a template moved to another installation keeps
it, and is left out of the file when empty.
"""

import json
from datetime import time
from typing import Annotated, Any, Literal

from pydantic import Field, ValidationError

from tutti.api.models import CLOCK, RequestModel, Shown
from tutti.i18n import _
from tutti.models import ProjectKind, TaskPriority
from tutti.modules.organisation.blueprint import (
    MAX_ENTRIES,
    MAX_EVENT_DAYS,
    MAX_OFFSET,
    Blueprint,
    ChecklistPlan,
    ItemPlan,
    MilestonePlan,
    PackagePlan,
    TaskPlan,
    check_blueprint,
)
from tutti.modules.organisation.service import (
    MAX_DESCRIPTION,
    MAX_NAME,
    MAX_WAITS,
    PlanningError,
)

FORMAT = "tutti.organisation.template"
VERSION = 1
# Largest file the import reads, a template with a thousand tasks stays far below
MAX_FILE_BYTES = 2_000_000
# Messages of Pydantic shown at most when a file does not fit the format
MAX_SHOWN_ERRORS = 3
TIME_PATTERN = f"^{CLOCK.pattern}$"
KEY_LENGTH = 64
# A key somewhere else in the document; one that names nothing is refused
DocKey = Annotated[str, Shown(max_length=KEY_LENGTH)]
KEY_FIELD = Field(min_length=1, max_length=KEY_LENGTH, description="Key inside the document")
ROLE_FIELD = Field(
    None, max_length=MAX_NAME, description="Function of the responsible person, e.g. `Kassier`"
)
OFFSET_DOC = "Days from the anchor day, negative before it"
# Days around the anchor day, checked by ``check_blueprint``
Offset = Annotated[int, Shown(minimum=-MAX_OFFSET, maximum=MAX_OFFSET)]
# Length of ``origin`` as the template tables store it (#620)
ORIGIN_LENGTH = 300
ORIGIN_FIELD = Field(
    None,
    max_length=ORIGIN_LENGTH,
    description="Name of the project whose feedback added or changed it (#620)",
)


class _Strict(RequestModel):
    """Base of the document parts: unknown fields are refused, so typos do not vanish."""


class PackageDoc(_Strict):
    """A work package of a template."""

    key: str = KEY_FIELD
    name: str = Field(min_length=1, max_length=MAX_NAME)
    description: str | None = Field(None, max_length=MAX_DESCRIPTION)
    role: str | None = ROLE_FIELD
    starts_offset: Offset | None = Field(None, description=OFFSET_DOC)
    ends_offset: Offset | None = Field(None, description=OFFSET_DOC)


class TaskDoc(_Strict):
    """A task of a template."""

    key: str = KEY_FIELD
    title: str = Field(min_length=1, max_length=MAX_NAME)
    package: str | None = Field(None, max_length=64, description="Key of its work package")
    description: str | None = Field(None, max_length=MAX_DESCRIPTION)
    role: str | None = ROLE_FIELD
    starts_offset: Offset | None = Field(None, description=OFFSET_DOC)
    start_time: str | None = Field(None, pattern=TIME_PATTERN, description="`HH:MM`")
    due_offset: Offset | None = Field(None, description=OFFSET_DOC)
    due_time: str | None = Field(None, pattern=TIME_PATTERN, description="`HH:MM`")
    priority: TaskPriority = TaskPriority.NORMAL
    depends_on: list[DocKey] = Field(
        default_factory=list, max_length=MAX_WAITS, description="Keys of tasks and milestones"
    )
    origin: str | None = ORIGIN_FIELD


class MilestoneDoc(_Strict):
    """A milestone of a template."""

    key: str = KEY_FIELD
    name: str = Field(min_length=1, max_length=MAX_NAME)
    due_offset: Offset = Field(description=OFFSET_DOC)
    due_time: str | None = Field(None, pattern=TIME_PATTERN, description="`HH:MM`")
    package: str | None = Field(None, max_length=64, description="Key of its work package")
    depends_on: list[DocKey] = Field(
        default_factory=list, max_length=MAX_WAITS, description="Keys of tasks and milestones"
    )


class ItemDoc(_Strict):
    """An item of a checklist of a template."""

    title: str = Field(min_length=1, max_length=MAX_NAME)
    role: str | None = ROLE_FIELD
    at_time: str | None = Field(None, pattern=TIME_PATTERN, description="`HH:MM`")
    origin: str | None = ORIGIN_FIELD


class ChecklistDoc(_Strict):
    """A checklist of a template."""

    key: str = KEY_FIELD
    name: str = Field(min_length=1, max_length=MAX_NAME)
    package: str | None = Field(None, max_length=64, description="Key of its work package")
    items: list[ItemDoc] = Field(default_factory=list, max_length=MAX_ENTRIES)


class TemplateDocument(_Strict):
    """A whole template; export file, import file and body of the API are the same."""

    format: Literal["tutti.organisation.template"] = FORMAT
    version: Literal[1] = VERSION
    name: str = Field(min_length=1, max_length=MAX_NAME)
    kind: ProjectKind = ProjectKind.EVENT
    description: str | None = Field(None, max_length=MAX_DESCRIPTION)
    location: str | None = Field(None, max_length=MAX_NAME)
    event_days: Annotated[int, Shown(minimum=1, maximum=MAX_EVENT_DAYS)] | None = Field(
        1, description="Number of event days for `event`, `null` for `project`"
    )
    starts_offset: Offset | None = Field(
        None,
        description="First day of the planning, " + OFFSET_DOC + "; for `project` empty or 0, "
        "the first day is its anchor day",
    )
    ends_offset: Offset | None = Field(None, description="Last day of the planning, " + OFFSET_DOC)
    lead_role: str | None = Field(None, max_length=MAX_NAME, description="Function of the lead")
    packages: list[PackageDoc] = Field(default_factory=list, max_length=MAX_ENTRIES)
    tasks: list[TaskDoc] = Field(default_factory=list, max_length=MAX_ENTRIES)
    milestones: list[MilestoneDoc] = Field(default_factory=list, max_length=MAX_ENTRIES)
    checklists: list[ChecklistDoc] = Field(default_factory=list, max_length=MAX_ENTRIES)
    extras: dict[str, Any] = Field(
        default_factory=dict, description="Data of further parts by their key; unknown ones drop"
    )


def _time(value: str | None) -> time | None:
    """Reads a time of day of the document.

    :param value: ``HH:MM`` or ``None``.
    :return: The time.
    """
    return time.fromisoformat(value) if value else None


def _text(value: time | None) -> str | None:
    """Writes a time of day for the document.

    :param value: The time or ``None``.
    :return: ``HH:MM`` or ``None``.
    """
    return value.strftime("%H:%M") if value else None


def to_blueprint(document: TemplateDocument) -> Blueprint:
    """Turns a document into a checked blueprint.

    :param document: The document, already valid for Pydantic.
    :return: The blueprint.
    :raises PlanningError: when a rule of templates is broken.
    """
    plan = Blueprint(
        name=document.name,
        kind=document.kind,
        description=document.description,
        location=document.location,
        event_days=document.event_days,
        starts=document.starts_offset,
        ends=document.ends_offset,
        lead_role=document.lead_role,
        packages=[
            PackagePlan(
                key=each.key,
                name=each.name,
                description=each.description,
                role=each.role,
                starts=each.starts_offset,
                ends=each.ends_offset,
            )
            for each in document.packages
        ],
        tasks=[
            TaskPlan(
                key=each.key,
                title=each.title,
                package=each.package,
                description=each.description,
                role=each.role,
                starts=each.starts_offset,
                start_time=_time(each.start_time),
                due=each.due_offset,
                due_time=_time(each.due_time),
                priority=each.priority,
                depends_on=list(each.depends_on),
                origin=each.origin or None,
            )
            for each in document.tasks
        ],
        milestones=[
            MilestonePlan(
                key=each.key,
                name=each.name,
                due=each.due_offset,
                due_time=_time(each.due_time),
                package=each.package,
                depends_on=list(each.depends_on),
            )
            for each in document.milestones
        ],
        checklists=[
            ChecklistPlan(
                key=each.key,
                name=each.name,
                package=each.package,
                items=[
                    ItemPlan(
                        title=item.title,
                        role=item.role,
                        at_time=_time(item.at_time),
                        origin=item.origin or None,
                    )
                    for item in each.items
                ],
            )
            for each in document.checklists
        ],
        extras=dict(document.extras),
    )
    return check_blueprint(plan)


def document_keys(plan: Blueprint) -> dict[str, str]:
    """Maps the keys of a blueprint (row ids of a template) to the short keys of its document.

    The short keys count per kind in the order of the blueprint: ``p1`` for the first work
    package, ``t1`` for the first task, ``m1`` for a milestone, ``c1`` for a checklist.

    :param plan: The blueprint, e.g. read from a template.
    :return: Key of the blueprint to short key.
    """
    keys: dict[str, str] = {}
    for prefix, entries in (
        ("p", plan.packages),
        ("t", plan.tasks),
        ("m", plan.milestones),
        ("c", plan.checklists),
    ):
        for number, entry in enumerate(entries, start=1):
            keys[entry.key] = f"{prefix}{number}"
    return keys


def to_document(plan: Blueprint) -> TemplateDocument:
    """Writes a blueprint as document, with short keys instead of ids and without persons.

    :param plan: The blueprint, e.g. read from a template.
    :return: The document.
    """
    keys = document_keys(plan)

    def key(value: str | None) -> str | None:
        """Maps a key of the blueprint to the short key of the document.

        :param value: Key or ``None``.
        :return: Short key, ``None`` for none.
        """
        return keys.get(value) if value else None

    return TemplateDocument(
        name=plan.name,
        kind=plan.kind,
        description=plan.description,
        location=plan.location,
        event_days=plan.event_days,
        starts_offset=plan.starts,
        ends_offset=plan.ends,
        lead_role=plan.lead_role,
        packages=[
            PackageDoc(
                key=keys[each.key],
                name=each.name,
                description=each.description,
                role=each.role,
                starts_offset=each.starts,
                ends_offset=each.ends,
            )
            for each in plan.packages
        ],
        tasks=[
            TaskDoc(
                key=keys[each.key],
                title=each.title,
                package=key(each.package),
                description=each.description,
                role=each.role,
                starts_offset=each.starts,
                start_time=_text(each.start_time),
                due_offset=each.due,
                due_time=_text(each.due_time),
                priority=each.priority,
                depends_on=[keys[item] for item in each.depends_on if item in keys],
                origin=each.origin,
            )
            for each in plan.tasks
        ],
        milestones=[
            MilestoneDoc(
                key=keys[each.key],
                name=each.name,
                due_offset=each.due,
                due_time=_text(each.due_time),
                package=key(each.package),
                depends_on=[keys[item] for item in each.depends_on if item in keys],
            )
            for each in plan.milestones
        ],
        checklists=[
            ChecklistDoc(
                key=keys[each.key],
                name=each.name,
                package=key(each.package),
                items=[
                    ItemDoc(
                        title=item.title,
                        role=item.role,
                        at_time=_text(item.at_time),
                        origin=item.origin,
                    )
                    for item in each.items
                ],
            )
            for each in plan.checklists
        ],
        extras=dict(plan.extras),
    )


def _location(parts: tuple[int | str, ...]) -> str:
    """Writes where in the document Pydantic found a problem.

    :param parts: Location of the error.
    :return: Path such as ``tasks.3.due_offset``.
    """
    return ".".join(str(part) for part in parts) or _("Datei")


def read_file(data: bytes) -> Blueprint:
    """Reads an uploaded template file and checks it like a form.

    :param data: Bytes of the file.
    :return: The checked blueprint.
    :raises PlanningError: for a file that is too big, no JSON, not a template of this format or
        breaks a rule; the message names where.
    """
    if len(data) > MAX_FILE_BYTES:
        raise PlanningError(_("Die Datei ist zu groß für eine Vorlage."), "file")
    try:
        raw = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise PlanningError(_("Die Datei ist keine JSON-Datei."), "file") from None
    if not isinstance(raw, dict) or raw.get("format") != FORMAT:
        raise PlanningError(_("Die Datei ist keine Vorlage aus Tutti."), "file")
    if raw.get("version") != VERSION:
        raise PlanningError(_("Diese Version des Vorlagenformats kennt Tutti nicht."), "file")
    try:
        document = TemplateDocument.model_validate(raw)
    except ValidationError as error:
        shown = "; ".join(
            f"{_location(each['loc'])}: {each['msg']}" for each in error.errors()[:MAX_SHOWN_ERRORS]
        )
        raise PlanningError(
            _("Die Datei passt nicht zum Vorlagenformat ({shown}).").format(shown=shown), "file"
        ) from None
    try:
        return to_blueprint(document)
    except PlanningError as error:
        raise PlanningError(
            _("Die Vorlage in der Datei ist fehlerhaft: {error}").format(error=error), "file"
        ) from None


def write_file(plan: Blueprint) -> bytes:
    """Writes a blueprint as template file.

    :param plan: The blueprint.
    :return: UTF-8 JSON, indented for people who read it.
    """
    document = to_document(plan)
    data = document.model_dump(mode="json")
    # Files of templates without feedback look as before #620
    for entry in [*data["tasks"], *(item for each in data["checklists"] for item in each["items"])]:
        if entry.get("origin") is None:
            entry.pop("origin", None)
    return (json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
