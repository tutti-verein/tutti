# SPDX-License-Identifier: AGPL-3.0-or-later
"""Collects the tasks of a member from all modules and finds the module a task is handed to (#597).

``tutti.modules.task_source_modules`` is the one rule for "which modules give this member
tasks": the group has the module on, the module announces a source and the member holds
its permission. The page, the API and the sidebar entry all ask it, so they never drift
apart. An app admin or service user without membership has no own tasks. The core never
looks into the tasks it lists: what a module puts into a ``PersonalTask`` is the module's
decision, and the module checks the rights for it.
"""

from datetime import date

from sqlalchemy.orm import Session

from tutti.access import GroupContext
from tutti.modules import ModuleSpec, enabled_modules, task_source_modules
from tutti.personal_tasks.kinds import PersonalTask, TaskTarget

# Sort key of a task without a due day: after every real day
_FAR = date.max


def personal_tasks(db: Session, ctx: GroupContext) -> list[PersonalTask]:
    """Collects the open tasks of the member from every module that offers some.

    :param db: Database session.
    :param ctx: Group, user and permissions of the request.
    :return: The tasks of all modules, the next due first, those without a day last; a day ties
        by module in registry order and then in the order the module gave them.
    """
    found: list[PersonalTask] = []
    for module in task_source_modules(ctx):
        source = module.personal_tasks
        found.extend(source.tasks(db, ctx))  # type: ignore[union-attr]
    return sorted(found, key=lambda task: (task.due_on is None, task.due_on or _FAR))


def task_target(ctx: GroupContext) -> tuple[ModuleSpec, TaskTarget] | None:
    """Finds the module that accepts handed-over tasks in the group of the request.

    :param ctx: Group, user and permissions of the request.
    :return: Spec and target of the first enabled module with a target the member may use, or
        ``None`` when there is none (module off or permission missing).
    """
    for module in enabled_modules(ctx.group):
        target = module.task_target
        if target is not None and ctx.can(target.permission):
            return module, target
    return None
