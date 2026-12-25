# SPDX-License-Identifier: AGPL-3.0-or-later
"""The meeting templates of the committee (#593): create, change, copy, delete, one default.

A template is the blueprint a meeting is made from: title, place, times and the rubrics in order,
each with building blocks (appointments and invitations, birthdays) and a text preset. Several
templates per group are possible ("Ausschusssitzung", "Hauptversammlung"), at most one is the
default. A meeting copies what it needs (``meetings.create_meeting``), so changing or deleting a
template never touches a meeting made from it. ``template_from_meeting`` saves the structure of a
meeting as a new template (#594): rubrics, order and blocks, never what was written in it.
"""

import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import time
from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from tutti.change_seq import lock_groups
from tutti.error_codes import coded
from tutti.history.service import record_event
from tutti.i18n import _
from tutti.models import (
    CommitteeMeeting,
    CommitteeRubric,
    CommitteeSection,
    CommitteeTemplate,
    CommitteeTemplateSection,
    Group,
)
from tutti.modules.ausschuss.assembly_rules import (
    AssemblyRules,
    apply_assembly,
    assembly_rules_of,
    checked_assembly,
)
from tutti.modules.ausschuss.common import (
    MAX_TEXT,
    CommitteeError,
    changes_of,
    check_times,
    required_text,
    text_or_none,
    values_of,
)
from tutti.modules.ausschuss.history import TEMPLATE_FIELDS, TEMPLATE_KIND
from tutti.modules.ausschuss.loading import rubric_in_group
from tutti.modules.ausschuss.quorum import (
    Rules,
    apply_rules,
    checked_rules,
    require_open_quorum,
    rules_of,
)
from tutti.modules.ausschuss.rubrics import create_rubric, rubrics_of
from tutti.modules.ausschuss.snapshot import BLOCK_APPOINTMENTS, BLOCK_BIRTHDAYS

# Building blocks a rubric of a template can carry
BLOCKS = (BLOCK_APPOINTMENTS, BLOCK_BIRTHDAYS)
# Most rubrics in one template, far more than any agenda has
MAX_SECTIONS = 50


@dataclass(frozen=True)
class SectionValues:
    """A rubric in a template.

    :param rubric_id: Rubric of the group.
    :param blocks: Building blocks, ``appointments`` and ``birthdays``.
    :param preset: Markdown the preparation of a new item of this rubric starts with.
    """

    rubric_id: uuid.UUID
    blocks: Sequence[str] = ()
    preset: str | None = None


@dataclass(frozen=True)
class TemplateValues:
    """What is entered for a template.

    :param name: Name of the template, how it is offered ("Sondersitzung Fest").
    :param title: Title a meeting made from it starts with.
    :param location: Place.
    :param starts_at: Start, on a quarter of an hour.
    :param ends_at: End, on a quarter of an hour.
    :param is_default: Whether it becomes the default of the group (takes it from another).
    :param sections: Rubrics in order; ``None`` leaves the rubrics of an existing template as
        they are, a list replaces them.
    :param rules: Rules of procedure (#754: quorum, majority, deciding vote, lines to sign);
        ``None`` leaves the rules of an existing template as they are and gives a new one the
        neutral defaults.
    :param assembly: Kind of the meeting and the rules of a general meeting (#755); ``None``
        leaves them as they are and gives a new template the kind ``committee``.
    """

    name: str
    title: str | None = None
    location: str | None = None
    starts_at: time | None = None
    ends_at: time | None = None
    is_default: bool = False
    sections: Sequence[SectionValues] | None = field(default=None)
    rules: Rules | None = field(default=None)
    assembly: AssemblyRules | None = field(default=None)


def templates_of(db: Session, group: Group) -> list[CommitteeTemplate]:
    """Lists the templates of the group, the default first, then by name.

    :param db: Database session.
    :param group: Group of the committee.
    :return: The templates.
    """
    return list(
        db.scalars(
            select(CommitteeTemplate)
            .where(CommitteeTemplate.group_id == group.id)
            .order_by(CommitteeTemplate.is_default.desc(), CommitteeTemplate.name)
        )
    )


def default_template(db: Session, group: Group) -> CommitteeTemplate | None:
    """Finds the default template of the group.

    :param db: Database session.
    :param group: Group of the committee.
    :return: The default template, ``None`` when none is marked.
    """
    return db.scalar(
        select(CommitteeTemplate).where(
            CommitteeTemplate.group_id == group.id, CommitteeTemplate.is_default.is_(True)
        )
    )


def template_sections(
    db: Session, template: CommitteeTemplate
) -> list[tuple[CommitteeTemplateSection, CommitteeRubric]]:
    """Lists the rubrics of a template in order.

    :param db: Database session.
    :param template: The template.
    :return: Each section with its rubric.
    """
    return [
        (section, rubric)
        for section, rubric in db.execute(
            select(CommitteeTemplateSection, CommitteeRubric)
            .join(CommitteeRubric, CommitteeRubric.id == CommitteeTemplateSection.rubric_id)
            .where(CommitteeTemplateSection.template_id == template.id)
            .order_by(CommitteeTemplateSection.position)
        ).tuples()
    ]


def _section_names(db: Session, template: CommitteeTemplate) -> list[str]:
    """Names the rubrics of a template in order, for the history.

    :param db: Database session.
    :param template: The template.
    :return: Names of the rubrics.
    """
    return [rubric.name for _section, rubric in template_sections(db, template)]


def _section_state(db: Session, template: CommitteeTemplate) -> list[list[object]]:
    """Describes the rubrics of a template with blocks and preset, to see whether they changed.

    :param db: Database session.
    :param template: The template.
    :return: ``[rubric id, blocks, preset]`` per section in order.
    """
    return [
        [str(rubric.id), list(section.blocks), section.preset]
        for section, rubric in template_sections(db, template)
    ]


def _checked_blocks(blocks: Sequence[str], field: str) -> list[str]:
    """Checks the building blocks of a rubric and drops repeats.

    :param blocks: Entered blocks.
    :param field: Path of the list in the request, for the message.
    :return: The blocks in the order entered, each once.
    :raises CommitteeError: for a block that does not exist.
    """
    checked: list[str] = []
    for block in blocks:
        if block not in BLOCKS:
            raise CommitteeError(_("Dieser Baustein ist unbekannt."), field)
        if block not in checked:
            checked.append(block)
    return checked


def _write_sections(
    db: Session,
    group: Group,
    template: CommitteeTemplate,
    sections: Sequence[SectionValues],
    *,
    allow_archived: bool = False,
) -> None:
    """Replaces the rubrics of a template with the entered ones, in order.

    A rubric that the template already lists may be archived; a new archived one is refused.

    :param db: Database session.
    :param group: Group of the committee.
    :param template: The template.
    :param sections: Entered rubrics in order.
    :param allow_archived: Take archived rubrics too (saving a meeting keeps what it had).
    :raises CommitteeError: for a rubric twice, an unknown block or a too long preset.
    :raises LookupError: when a rubric is not one of the group.
    """
    if len(sections) > MAX_SECTIONS:
        raise CommitteeError(
            _("Eine Vorlage hat höchstens {limit} Rubriken.").format(limit=MAX_SECTIONS),
            "sections",
        )
    listed = {section.rubric_id for section, _rubric in template_sections(db, template)}
    seen: set[uuid.UUID] = set()
    rows = []
    for position, entered in enumerate(sections):
        rubric = rubric_in_group(db, group, entered.rubric_id)
        if rubric.id in seen:
            raise CommitteeError(
                _("Eine Rubrik kommt in der Vorlage nur einmal vor."),
                f"sections.{position}.rubric_id",
            )
        seen.add(rubric.id)
        if rubric.archived and not allow_archived and rubric.id not in listed:
            raise coded(
                CommitteeError(
                    _("Die Rubrik „{name}“ ist archiviert.").format(name=rubric.name),
                    f"sections.{position}.rubric_id",
                ),
                "archived",
            )
        rows.append(
            CommitteeTemplateSection(
                group_id=group.id,
                template_id=template.id,
                rubric_id=rubric.id,
                position=position,
                blocks=_checked_blocks(entered.blocks, f"sections.{position}.blocks"),
                preset=text_or_none(
                    entered.preset, f"sections.{position}.preset", _("Die Textvorgabe"), MAX_TEXT
                ),
            )
        )
    for section, _rubric in template_sections(db, template):
        db.delete(section)
    db.flush()
    db.add_all(rows)
    db.flush()


def _apply_template(template: CommitteeTemplate, values: TemplateValues) -> None:
    """Checks the values of a template and writes them into it.

    :param template: The template to fill.
    :param values: Entered values.
    :raises CommitteeError: when a value breaks a rule.
    """
    template.name = required_text(values.name, "name", _("Der Name"))
    template.title = text_or_none(values.title, "title", _("Der Titel"))
    template.location = text_or_none(values.location, "location", _("Der Ort"))
    template.starts_at, template.ends_at = check_times(values.starts_at, values.ends_at)
    if values.rules is not None:
        apply_rules(template, checked_rules(values.rules))
    if values.assembly is not None:
        apply_assembly(template, checked_assembly(values.assembly))
    require_open_quorum(template.kind, rules_of(template))


def _make_default(db: Session, group: Group, template: CommitteeTemplate) -> None:
    """Makes a template the default of the group, taking the mark from the old default.

    :param db: Database session.
    :param group: Group of the committee.
    :param template: The new default.
    """
    lock_groups(db, [group.id])  # The bulk update writes before a flush would lock it
    db.execute(
        update(CommitteeTemplate)
        .where(
            CommitteeTemplate.group_id == group.id,
            CommitteeTemplate.is_default.is_(True),
            CommitteeTemplate.id != template.id,
        )
        .values(is_default=False)
        .execution_options(synchronize_session="fetch")
    )
    template.is_default = True
    db.flush()


def create_template(db: Session, group: Group, values: TemplateValues) -> CommitteeTemplate:
    """Creates a template; the first one of a group becomes its default.

    :param db: Database session, the caller commits.
    :param group: Group of the committee.
    :param values: Entered values, ``sections`` are the rubrics in order.
    :return: The new template, flushed.
    :raises CommitteeError: when a value breaks a rule.
    :raises LookupError: when a rubric is not one of the group.
    """
    template = CommitteeTemplate(id=uuid.uuid4(), group_id=group.id, is_default=False)
    apply_rules(template, Rules())
    apply_assembly(template, AssemblyRules())
    _apply_template(template, values)
    first = not db.scalar(
        select(func.count())
        .select_from(CommitteeTemplate)
        .where(CommitteeTemplate.group_id == group.id)
    )
    db.add(template)
    db.flush()
    if values.sections:
        _write_sections(db, group, template, values.sections)
    if values.is_default or first:
        _make_default(db, group, template)
    record_event(
        db,
        group_id=group.id,
        kind=TEMPLATE_KIND,
        object_id=template.id,
        event="created",
        data={**recorded_values(template), "sections": _section_names(db, template)},
    )
    return template


def recorded_values(template: CommitteeTemplate) -> dict[str, Any]:
    """Reads the fields of a template the history compares.

    The share of the quorum is one entry ``1/2``, so a change reads "1/2 → 2/3" even when only
    the numerator or only the denominator changed.

    :param template: The template.
    :return: Values by name.
    """
    values = values_of(template, [name for name in TEMPLATE_FIELDS if name != "quorum_share"])
    values["quorum_share"] = f"{template.quorum_numerator}/{template.quorum_denominator}"
    return values


def update_template(
    db: Session, group: Group, template: CommitteeTemplate, values: TemplateValues
) -> CommitteeTemplate:
    """Changes a template and records what changed.

    ``is_default`` set to ``True`` takes the mark from the old default; set to ``False`` it
    leaves the group without a default. ``sections`` of ``None`` keep the rubrics.

    :param db: Database session, the caller commits.
    :param group: Group of the request.
    :param template: The template, loaded with ``loading.template_in_group``.
    :param values: Entered values.
    :return: The template, flushed.
    :raises CommitteeError: when a value breaks a rule.
    :raises LookupError: when a rubric is not one of the group.
    """
    before = recorded_values(template)
    _apply_template(template, values)
    if values.is_default:
        _make_default(db, group, template)
    else:
        template.is_default = False
    db.flush()
    changes = changes_of(before, recorded_values(template))
    if changes:
        record_event(
            db,
            group_id=group.id,
            kind=TEMPLATE_KIND,
            object_id=template.id,
            event="updated",
            data={"changes": changes},
        )
    if values.sections is not None:
        old_state = _section_state(db, template)
        old_names = _section_names(db, template)
        _write_sections(db, group, template, values.sections)
        if _section_state(db, template) != old_state:
            record_event(
                db,
                group_id=group.id,
                kind=TEMPLATE_KIND,
                object_id=template.id,
                event="sections",
                data={"sections": [old_names, _section_names(db, template)]},
            )
    return template


def copy_template(
    db: Session, group: Group, template: CommitteeTemplate, name: str | None = None
) -> CommitteeTemplate:
    """Copies a template with its rubrics, blocks and presets; the copy is never the default.

    :param db: Database session, the caller commits.
    :param group: Group of the committee.
    :param template: The template to copy.
    :param name: Name of the copy; left out, "<name> (Kopie)".
    :return: The copy, flushed.
    :raises CommitteeError: when the name is too long.
    """
    copy = CommitteeTemplate(
        id=uuid.uuid4(),
        group_id=group.id,
        name=required_text(
            name or _("{name} (Kopie)").format(name=template.name), "name", _("Der Name")
        ),
        title=template.title,
        location=template.location,
        starts_at=template.starts_at,
        ends_at=template.ends_at,
        is_default=False,
    )
    apply_rules(copy, rules_of(template))
    apply_assembly(copy, assembly_rules_of(template))
    db.add(copy)
    db.flush()
    for section, _rubric in template_sections(db, template):
        db.add(
            CommitteeTemplateSection(
                group_id=group.id,
                template_id=copy.id,
                rubric_id=section.rubric_id,
                position=section.position,
                blocks=list(section.blocks),
                preset=section.preset,
            )
        )
    db.flush()
    record_event(
        db,
        group_id=group.id,
        kind=TEMPLATE_KIND,
        object_id=copy.id,
        event="copied",
        data={
            **recorded_values(copy),
            "source": template.name,
            "sections": _section_names(db, copy),
        },
    )
    return copy


def delete_template(db: Session, template: CommitteeTemplate) -> None:
    """Deletes a template; meetings made from it stay, without the link.

    :param db: Database session, the caller commits.
    :param template: The template.
    """
    record_event(
        db,
        group_id=template.group_id,
        kind=TEMPLATE_KIND,
        object_id=template.id,
        event="deleted",
        data={"name": template.name},
    )
    db.delete(template)
    db.flush()


def _rubric_for_section(db: Session, group: Group, section: CommitteeSection) -> CommitteeRubric:
    """Finds the rubric of a meeting section, or makes one when the section stands alone.

    A section made by hand has no rubric; the rubric of the same name is taken, else a new one
    of that name is created, so the structure of the meeting is not lost.

    :param db: Database session.
    :param group: Group of the committee.
    :param section: Section of a meeting.
    :return: Its rubric.
    """
    if section.rubric_id is not None:
        return rubric_in_group(db, group, section.rubric_id)
    for rubric in rubrics_of(db, group):
        if rubric.name.lower() == section.name.strip().lower():
            return rubric
    return create_rubric(db, group, section.name)


def template_from_meeting(
    db: Session, group: Group, meeting: CommitteeMeeting, name: str | None
) -> CommitteeTemplate:
    """Saves the structure of a meeting as a new template.

    Only the structure is taken: place and times, the rules of procedure (#754), the sections in
    order and their building blocks. No item, text, decision, task, attendance, person or title
    of the meeting is copied; the title of the template is its name. The new template is not the
    default.

    :param db: Database session, the caller commits.
    :param group: Group of the committee.
    :param meeting: The meeting, loaded with ``loading.meeting_in_group``.
    :param name: Name of the template.
    :return: The new template, flushed.
    :raises CommitteeError: when the name is empty or too long.
    """
    sections = db.scalars(
        select(CommitteeSection)
        .where(CommitteeSection.meeting_id == meeting.id)
        .order_by(CommitteeSection.position)
    ).all()
    template = CommitteeTemplate(id=uuid.uuid4(), group_id=group.id, is_default=False)
    _apply_template(
        template,
        TemplateValues(
            name=name or "",
            title=name,
            location=meeting.location,
            starts_at=meeting.starts_at,
            ends_at=meeting.ends_at,
            rules=rules_of(meeting),
            assembly=assembly_rules_of(meeting),
        ),
    )
    db.add(template)
    db.flush()
    entered: list[SectionValues] = []
    for section in sections:
        rubric = _rubric_for_section(db, group, section)
        if any(each.rubric_id == rubric.id for each in entered):
            continue
        entered.append(SectionValues(rubric_id=rubric.id, blocks=tuple(section.blocks)))
    _write_sections(db, group, template, entered, allow_archived=True)
    record_event(
        db,
        group_id=group.id,
        kind=TEMPLATE_KIND,
        object_id=template.id,
        event="from_meeting",
        data={**recorded_values(template), "sections": _section_names(db, template)},
    )
    return template
