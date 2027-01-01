# SPDX-License-Identifier: AGPL-3.0-or-later
"""Words the changes in the history of projects, tasks and requests of helpers (#1258).

The events hold ``{field: [old, new]}`` with keys, ISO days and the id of a work package. This
file names them for the page in the language of the reader; the API keeps the stored values. The
history must not tell more than the page of the object: a description only reads "geändert", so a
text that was taken out stays out, and the name of a person who is responsible shows only while
that person is a member or still entered in the project.
"""

import uuid
from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.orm import Session

from tutti.history.change_text import change_words, day_words, label_words, time_words
from tutti.history.people import people_by_object, person_words
from tutti.i18n import _
from tutti.models import (
    PlanningChecklist,
    PlanningChecklistItem,
    PlanningPackage,
    PlanningProject,
    PlanningTask,
)
from tutti.modules.organisation.helpers import STATUS_LABELS as REQUEST_STATUS_LABELS
from tutti.modules.organisation.service import (
    PROJECT_KIND_LABELS,
    PROJECT_STATUS_LABELS,
    TASK_PRIORITY_LABELS,
    TASK_STATUS_LABELS,
)

# Free text that can be long and private; the page only says that it changed
_HIDDEN = frozenset({"description"})
_PEOPLE = frozenset({"lead_name", "assignee_name"})
_DAYS = dict.fromkeys(
    (
        "starts_on",
        "ends_on",
        "event_starts_on",
        "event_ends_on",
        "closed_on",
        "due_on",
        "requested_on",
    ),
    day_words,
)
_PROJECT_WORDS: Mapping[str, Callable[[object], str]] = {
    **_DAYS,
    "kind": label_words(PROJECT_KIND_LABELS),
    "status": label_words(PROJECT_STATUS_LABELS),
}
_TASK_WORDS: Mapping[str, Callable[[object], str]] = {
    **_DAYS,
    "start_time": time_words,
    "due_time": time_words,
    "status": label_words(TASK_STATUS_LABELS),
    "priority": label_words(TASK_PRIORITY_LABELS),
}
_REQUEST_WORDS: Mapping[str, Callable[[object], str]] = {
    **_DAYS,
    "status": label_words(REQUEST_STATUS_LABELS),
}


@dataclass(frozen=True)
class KnownNames:
    """Names the history of a project or task may show.

    :param people: Members of the group and everybody entered in the project.
    :param packages: Name of the work packages of the project by their id as text.
    """

    people: frozenset[str] = frozenset()
    packages: Mapping[str, str] = field(default_factory=dict)


def known_names(db: Session, project: PlanningProject) -> KnownNames:
    """Loads the names the history of a project and its tasks may show.

    :param db: Database session.
    :param project: The project.
    :return: The names as they are now.
    """
    return known_names_of(db, project.group_id, [project.id])[project.id]


def known_names_of(
    db: Session, group_id: uuid.UUID, project_ids: Collection[uuid.UUID]
) -> dict[uuid.UUID, KnownNames]:
    """Does the same for several projects with the same few queries (#1458).

    :param db: Database session.
    :param group_id: Their group.
    :param project_ids: Ids of projects of the group.
    :return: The names by the id of the project.
    """
    task, package, checklist = PlanningTask, PlanningPackage, PlanningChecklist
    people = people_by_object(
        db,
        group_id,
        project_ids,
        select(PlanningProject.id, PlanningProject.lead_name).where(
            PlanningProject.id.in_(project_ids)
        ),
        select(task.project_id, task.assignee_name).where(task.project_id.in_(project_ids)),
        select(package.project_id, package.assignee_name).where(
            package.project_id.in_(project_ids)
        ),
        select(checklist.project_id, PlanningChecklistItem.assignee_name)
        .join(checklist, checklist.id == PlanningChecklistItem.checklist_id)
        .where(checklist.project_id.in_(project_ids)),
    )
    packages: dict[uuid.UUID, dict[str, str]] = {project_id: {} for project_id in project_ids}
    for project_id, package_id, name in db.execute(
        select(package.project_id, package.id, package.name).where(
            package.project_id.in_(project_ids)
        )
    ).tuples():
        packages[project_id][str(package_id)] = name
    return {
        project_id: KnownNames(people=people[project_id], packages=packages[project_id])
        for project_id in project_ids
    }


def project_change(known: KnownNames, name: str, values: object) -> str:
    """Words one change of a project.

    :param known: Names the reader may see.
    :param name: Field name.
    :param values: Stored change.
    :return: ``alt → neu`` or "geändert".
    """
    return _change(_PROJECT_WORDS, known, name, values)


def task_change(known: KnownNames, name: str, values: object) -> str:
    """Words one change of a task.

    :param known: Names the reader may see.
    :param name: Field name.
    :param values: Stored change.
    :return: ``alt → neu`` or "geändert".
    """
    return _change(_TASK_WORDS, known, name, values)


def request_change(name: str, values: object) -> str:
    """Words one change of a request; its history holds no names.

    :param name: Field name.
    :param values: Stored change.
    :return: ``alt → neu`` or "geändert".
    """
    return change_words(values, _REQUEST_WORDS.get(name, str))


def _change(
    words: Mapping[str, Callable[[object], str]], known: KnownNames, name: str, values: object
) -> str:
    """Words one change of a project or a task.

    :param words: Words of the fields that are no plain text.
    :param known: Names the reader may see.
    :param name: Field name.
    :param values: Stored change.
    :return: ``alt → neu`` or "geändert".
    """
    if name in _HIDDEN:
        return _("geändert")
    if name in _PEOPLE:
        return change_words(values, person_words(known.people))
    if name == "package":
        # Deleted, or the id of another installation after an import
        return change_words(
            values, lambda value: known.packages.get(str(value), _("früheres Arbeitspaket"))
        )
    return change_words(values, words.get(name, str))
