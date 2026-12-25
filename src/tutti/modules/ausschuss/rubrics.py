# SPDX-License-Identifier: AGPL-3.0-or-later
"""The rubrics of the committee agenda (#593): create, rename, order, archive, delete.

A rubric ("Vorstand", "Finanzen") is a heading of the agenda. Meetings copy its name into their
sections, so renaming a rubric never changes a past meeting. A rubric that a meeting section or a
template still uses cannot be deleted, only archived: an archived rubric stays in old minutes and
templates but is no longer offered for new ones. The first start of a club is eased by
``create_default_rubrics``, which only runs on request and never adds a rubric that exists.
"""

import uuid
from collections.abc import Sequence
from dataclasses import dataclass

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from tutti.error_codes import coded
from tutti.history.service import record_event
from tutti.i18n import N_, SUPPORTED, _, gettext, translations
from tutti.models import (
    CommitteeRubric,
    CommitteeSection,
    CommitteeTemplateSection,
    Group,
)
from tutti.modules.ausschuss.common import (
    CommitteeError,
    changes_of,
    required_text,
    values_of,
)
from tutti.modules.ausschuss.history import RUBRIC_FIELDS, RUBRIC_KIND
from tutti.modules.ausschuss.loading import rubric_in_group

# The usual rubrics of a club's minutes, in order. The German text is the stored source language
# and the key for the comparison; ``create_default_rubrics`` writes it in the language of the
# request (the English texts are in the catalog), the club may rename them afterwards.
DEFAULT_RUBRICS: tuple[str, ...] = (
    N_("Vorstand"),
    N_("Musik"),
    N_("Jugend"),
    N_("Organisation"),
    N_("Finanzen"),
    N_("Marketing"),
    N_("Veranstaltungen"),
    N_("Sonstiges"),
)


@dataclass(frozen=True)
class RubricRow:
    """A rubric with the number of places that use it.

    :param rubric: The rubric.
    :param meetings: Sections of meetings that were made from it.
    :param templates: Templates that list it.
    """

    rubric: CommitteeRubric
    meetings: int
    templates: int

    @property
    def in_use(self) -> bool:
        """Tells whether a meeting or a template still uses the rubric.

        :return: ``True`` when it cannot be deleted.
        """
        return bool(self.meetings or self.templates)


def rubrics_of(
    db: Session, group: Group, *, include_archived: bool = True
) -> list[CommitteeRubric]:
    """Lists the rubrics of the group in their order.

    :param db: Database session.
    :param group: Group of the committee.
    :param include_archived: ``False`` leaves out the archived rubrics.
    :return: The rubrics by position, then name.
    """
    statement = select(CommitteeRubric).where(CommitteeRubric.group_id == group.id)
    if not include_archived:
        statement = statement.where(CommitteeRubric.archived.is_(False))
    return list(db.scalars(statement.order_by(CommitteeRubric.position, CommitteeRubric.name)))


def rubric_rows(db: Session, group: Group, *, include_archived: bool = True) -> list[RubricRow]:
    """Lists the rubrics of the group with their use.

    :param db: Database session.
    :param group: Group of the committee.
    :param include_archived: ``False`` leaves out the archived rubrics.
    :return: One row per rubric in their order.
    """
    meetings = dict(
        db.execute(
            select(CommitteeSection.rubric_id, func.count())
            .where(CommitteeSection.group_id == group.id, CommitteeSection.rubric_id.is_not(None))
            .group_by(CommitteeSection.rubric_id)
        )
        .tuples()
        .all()
    )
    templates = dict(
        db.execute(
            select(CommitteeTemplateSection.rubric_id, func.count())
            .where(CommitteeTemplateSection.group_id == group.id)
            .group_by(CommitteeTemplateSection.rubric_id)
        )
        .tuples()
        .all()
    )
    return [
        RubricRow(rubric, meetings.get(rubric.id, 0), templates.get(rubric.id, 0))
        for rubric in rubrics_of(db, group, include_archived=include_archived)
    ]


def rubric_row(db: Session, rubric: CommitteeRubric) -> RubricRow:
    """Counts the use of one rubric.

    :param db: Database session.
    :param rubric: The rubric.
    :return: The rubric with its use.
    """
    meetings = db.scalar(
        select(func.count())
        .select_from(CommitteeSection)
        .where(CommitteeSection.rubric_id == rubric.id)
    )
    templates = db.scalar(
        select(func.count())
        .select_from(CommitteeTemplateSection)
        .where(CommitteeTemplateSection.rubric_id == rubric.id)
    )
    return RubricRow(rubric, meetings or 0, templates or 0)


def _checked_name(db: Session, group: Group, name: str | None, own_id: uuid.UUID | None) -> str:
    """Trims the name of a rubric and checks that the group has no other one by that name.

    :param db: Database session.
    :param group: Group of the committee.
    :param name: Entered name.
    :param own_id: The rubric that is renamed, so it does not clash with itself.
    :return: The trimmed name.
    :raises CommitteeError: when it is empty, too long or taken (upper and lower case alike).
    """
    clean = required_text(name, "name", _("Der Name"))
    statement = (
        select(func.count())
        .select_from(CommitteeRubric)
        .where(
            CommitteeRubric.group_id == group.id,
            func.lower(CommitteeRubric.name) == clean.lower(),
        )
    )
    if own_id is not None:
        statement = statement.where(CommitteeRubric.id != own_id)
    taken = db.scalar(statement)
    if taken:
        raise coded(
            CommitteeError(_("Es gibt schon eine Rubrik mit diesem Namen."), "name"),
            "already_exists",
        )
    return clean


def _next_position(db: Session, group: Group) -> int:
    """Finds the place behind the last rubric.

    :param db: Database session.
    :param group: Group of the committee.
    :return: The position for a new rubric.
    """
    last = db.scalar(
        select(func.max(CommitteeRubric.position)).where(CommitteeRubric.group_id == group.id)
    )
    return 0 if last is None else last + 1


def create_rubric(db: Session, group: Group, name: str | None) -> CommitteeRubric:
    """Adds a rubric at the end of the order.

    :param db: Database session, the caller commits.
    :param group: Group of the committee.
    :param name: Name of the rubric.
    :return: The new rubric, flushed.
    :raises CommitteeError: when the name is empty, too long or taken.
    """
    rubric = CommitteeRubric(
        id=uuid.uuid4(),
        group_id=group.id,
        name=_checked_name(db, group, name, None),
        position=_next_position(db, group),
        archived=False,
    )
    db.add(rubric)
    db.flush()
    record_event(
        db,
        group_id=group.id,
        kind=RUBRIC_KIND,
        object_id=rubric.id,
        event="created",
        data=values_of(rubric, RUBRIC_FIELDS),
    )
    return rubric


def rename_rubric(
    db: Session, group: Group, rubric: CommitteeRubric, name: str | None
) -> CommitteeRubric:
    """Renames a rubric; past meetings keep the name they copied.

    :param db: Database session, the caller commits.
    :param group: Group of the committee.
    :param rubric: The rubric, loaded with ``loading.rubric_in_group``.
    :param name: New name.
    :return: The rubric, flushed.
    :raises CommitteeError: when the name is empty, too long or taken.
    """
    before = values_of(rubric, RUBRIC_FIELDS)
    rubric.name = _checked_name(db, group, name, rubric.id)
    db.flush()
    changes = changes_of(before, values_of(rubric, RUBRIC_FIELDS))
    if changes:
        record_event(
            db,
            group_id=group.id,
            kind=RUBRIC_KIND,
            object_id=rubric.id,
            event="updated",
            data={"changes": changes},
        )
    return rubric


def set_rubric_archived(db: Session, rubric: CommitteeRubric, archived: bool) -> CommitteeRubric:
    """Archives a rubric or takes it out of the archive.

    :param db: Database session, the caller commits.
    :param rubric: The rubric.
    :param archived: The wanted state.
    :return: The rubric, flushed.
    """
    if rubric.archived == archived:
        return rubric
    rubric.archived = archived
    db.flush()
    record_event(
        db,
        group_id=rubric.group_id,
        kind=RUBRIC_KIND,
        object_id=rubric.id,
        event="archived" if archived else "restored",
    )
    return rubric


def order_rubrics(db: Session, group: Group, ids: Sequence[uuid.UUID]) -> list[CommitteeRubric]:
    """Sorts the rubrics: the listed ones come first in the given order, the rest follows.

    :param db: Database session, the caller commits.
    :param group: Group of the committee.
    :param ids: Rubric ids in the wanted order.
    :return: All rubrics of the group in the new order.
    :raises CommitteeError: when an id occurs twice.
    :raises LookupError: when an id is not a rubric of the group.
    """
    if len(set(ids)) != len(ids):
        raise CommitteeError(_("Eine Rubrik kommt mehrfach in der Reihenfolge vor."), "ids")
    chosen = [rubric_in_group(db, group, rubric_id) for rubric_id in ids]
    rest = [rubric for rubric in rubrics_of(db, group) if rubric.id not in set(ids)]
    ordered = [*chosen, *rest]
    for position, rubric in enumerate(ordered):
        if rubric.position != position:
            rubric.position = position
    db.flush()
    return ordered


def delete_rubric(db: Session, rubric: CommitteeRubric) -> None:
    """Deletes a rubric that no meeting and no template uses.

    :param db: Database session, the caller commits.
    :param rubric: The rubric.
    :raises CommitteeError: when a meeting section or a template still uses it; archive it then.
    """
    if rubric_row(db, rubric).in_use:
        raise coded(
            CommitteeError(
                _(
                    "Die Rubrik wird in Sitzungen oder Vorlagen verwendet und kann nur "
                    "archiviert werden."
                )
            ),
            "in_use",
        )
    record_event(
        db,
        group_id=rubric.group_id,
        kind=RUBRIC_KIND,
        object_id=rubric.id,
        event="deleted",
        data={"name": rubric.name},
    )
    db.delete(rubric)
    db.flush()


def create_default_rubrics(db: Session, group: Group) -> list[CommitteeRubric]:
    """Adds the usual rubrics of a club that the group does not have yet.

    Runs only on request, never on its own. A rubric counts as present when the group has one
    with the German or the translated name, so pressing the button in the other language does
    not add every rubric twice. Archived rubrics count as present as well.

    :param db: Database session, the caller commits.
    :param group: Group of the committee.
    :return: The rubrics that were added, in order; empty when all exist.
    """
    existing = {rubric.name.lower() for rubric in rubrics_of(db, group)}
    created = []
    for german in DEFAULT_RUBRICS:
        name = gettext(german)
        known = {translations(language).ugettext(german).lower() for language in SUPPORTED}
        if known & existing:
            continue
        created.append(create_rubric(db, group, name))
        existing.add(name.lower())
    return created
