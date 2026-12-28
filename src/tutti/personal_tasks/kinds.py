# SPDX-License-Identifier: AGPL-3.0-or-later
"""What a module offers for the shared task list and for taking over tasks (#597).

A module names the tasks of the member asking in ``ModuleSpec.personal_tasks`` and, when it can
accept a task from another module, a ``TaskTarget`` in ``ModuleSpec.task_target``. The core
decides who sees what: a source counts only while the group has its module on and the member holds
the permission of the source. A ``PersonalTask`` carries only what the member may see about their
own duty: title, due day, status, a short context and the page where the module lets them change
it. It never carries the text of the minutes or of a project. This file imports nothing of the
modules, so the module registry can use it.
"""

import uuid
from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass
from datetime import date

from sqlalchemy.orm import Session

from tutti.access import GroupContext


@dataclass(frozen=True)
class PersonalTask:
    """One task of the member, as the shared list shows it.

    :param module: Key of the module the task belongs to (``organisation``, ``ausschuss``).
    :param id: Id of the task in its module.
    :param title: Title of the task.
    :param due_on: Day it is due, ``None`` without one.
    :param status: Stored status of the task (``open``, ``in_progress``), for clients.
    :param status_label: Translated name of the status.
    :param context: Short translated line where it comes from, e.g. the project or the day of
        the meeting; never the text of an agenda item.
    :param path: Page below ``/g/{slug}`` on which the module lets the member work on the task.
    :param overdue: Whether it is not done and the due day has passed.
    :param own_block: Whether the module shows it in a block of its own on the start page
        (minutes to sign), so the block of the tasks leaves it out (#1365).
    """

    module: str
    id: uuid.UUID
    title: str
    due_on: date | None
    status: str
    status_label: str
    context: str
    path: str
    overdue: bool
    own_block: bool = False


@dataclass(frozen=True)
class PersonalTaskSource:
    """The own tasks of a module for the shared list.

    :param permission: Permission a member needs for the tasks of the module (the "own" right
        of the module, so also members without the read permission get their tasks).
    :param tasks: Lists the open tasks of the member asking, the next due first.
    """

    permission: str
    tasks: Callable[[Session, GroupContext], list[PersonalTask]]


class TaskTargetError(Exception):
    """A handed-over task was refused; the message is German and shown as it is."""


@dataclass(frozen=True)
class TaskProject:
    """A place a task can be handed to (a project of the organisation).

    :param id: Id of the project.
    :param name: Name of the project.
    """

    id: uuid.UUID
    name: str


@dataclass(frozen=True)
class TaskHandover:
    """A task handed over from another module, as the target accepts it.

    :param target_id: Where it goes (the project).
    :param title: Title of the new task.
    :param due_on: Day it is due, ``None`` without one.
    :param membership_id: The one responsible member, ``None`` for none or a free name.
    :param name: Free-text name of the responsible person without account, ``None`` for none.
    :param description: Description of the new task, e.g. where it comes from; never the text of
        an agenda item.
    """

    target_id: uuid.UUID
    title: str
    due_on: date | None
    membership_id: uuid.UUID | None
    name: str | None
    description: str | None


@dataclass(frozen=True)
class TaskReference:
    """Where a handed-over task lives now, as the source module shows it.

    :param kind: Stored kind, ``<module>.<object>`` (``organisation.task``).
    :param id: Id of the task there.
    :param label: Name for the link, e.g. the title and the project.
    :param path: Page below ``/g/{slug}`` of the task, starting with a slash.
    """

    kind: str
    id: uuid.UUID
    label: str
    path: str


@dataclass(frozen=True)
class TaskTarget:
    """A module that accepts tasks handed over from another module.

    :param kind: Kind of the tasks it creates, ``<module>.<object>``; stored by the source.
    :param permission: Permission needed to hand a task over to it.
    :param read_permission: Permission needed to see the references to its tasks.
    :param projects: Lists the places a member may hand a task to (open projects).
    :param accept: Creates the task and returns where it lives now; raises ``LookupError`` for a
        place of another group or ``TaskTargetError`` for a value that breaks a rule. The caller
        commits.
    :param describe: Looks up the tasks a source holds references to by id; an id missing from
        the result is gone or belongs to another group.
    """

    kind: str
    permission: str
    read_permission: str
    projects: Callable[[Session, GroupContext], list[TaskProject]]
    accept: Callable[[Session, GroupContext, TaskHandover], TaskReference]
    describe: Callable[
        [Session, uuid.UUID, Collection[uuid.UUID]], Mapping[uuid.UUID, TaskReference]
    ]
