# SPDX-License-Identifier: AGPL-3.0-or-later
"""Mapper events that keep the cost centers in step with groups and projects (#693).

The core creates, renames and moves groups and knows nothing of the bookkeeping, so the module
listens. A club whose books are set up (it has a row in ``accounting_settings``) gets a cost center
for every new group; one that is renamed takes its cost center along unless somebody gave that a
name of its own; one that moves to another club or to other books of its club leaves archived cost
centers behind, its own and those of its projects. The cost centers of a deleted group or project
stay in the archive, entries refer to them (#695). A project only has one after somebody switched
it on (``cost_centers.track_project``), its name follows too.

Everything runs on the connection of the flush, because a flush takes no new objects. Rows are
numbered for the app as in ``events.py``. Importing this module registers the events.
"""

from sqlalchemy import Connection, event, insert, inspect, or_, select, update

from tutti.models import (
    AccountingCostCenter,
    AccountingProposal,
    AccountingSettings,
    CostCenterKind,
    Group,
    PlanningProject,
)
from tutti.modules.buchhaltung.center_codes import NAME_LENGTH, free_code
from tutti.modules.buchhaltung.events import mark_naming, next_change


def _ensure(connection: Connection, group: Group) -> None:
    """Gives a group a cost center when the books of its club are set up.

    :param connection: Connection of the flush.
    :param group: The group, already written.
    """
    books_id = group.books_id
    if not connection.scalar(
        select(AccountingSettings.books_id).where(AccountingSettings.books_id == books_id)
    ):
        return
    table = AccountingCostCenter
    present = connection.scalar(
        select(table.id).where(table.books_id == books_id, table.group_id == group.id)
    )
    # Raising the counter locks the books, so the code stays free until the commit
    seq = next_change(connection, books_id)
    if present is not None:
        connection.execute(
            update(table).where(table.id == present).values(archived=False, change_seq=seq)
        )
        return
    codes = connection.scalars(select(table.code).where(table.books_id == books_id)).all()
    connection.execute(
        insert(table).values(
            books_id=books_id,
            name=group.name[:NAME_LENGTH],
            code=free_code(codes, group.slug),
            kind=CostCenterKind.GROUP,
            group_id=group.id,
            change_seq=seq,
        )
    )


def _change(connection: Connection, *where: object, **values: object) -> None:
    """Changes the cost centers that match and numbers each one.

    :param connection: Connection of the flush.
    :param where: Conditions.
    :param values: New values by column name.
    """
    table = AccountingCostCenter
    for center_id, books_id in connection.execute(
        select(table.id, table.books_id).where(*where)
    ).all():
        seq = next_change(connection, books_id)
        connection.execute(
            update(table).where(table.id == center_id).values(change_seq=seq, **values)
        )


def _before(target: object, name: str) -> object | None:
    """Reads the value a column had before this flush.

    :param target: The changed object.
    :param name: Name of the attribute.
    :return: The old value, ``None`` when it did not change.
    """
    history = inspect(target).attrs[name].history
    return history.deleted[0] if history.has_changes() and history.deleted else None


def _group_added(mapper, connection, target) -> None:  # noqa: ANN001
    """Gives a new group its cost center.

    :param mapper: Mapper of the class.
    :param connection: Connection of the flush.
    :param target: The group.
    """
    _ensure(connection, target)


def _group_changed(mapper, connection, target) -> None:  # noqa: ANN001
    """Follows a group that was renamed or got other books, also by moving to another club.

    :param mapper: Mapper of the class.
    :param connection: Connection of the flush.
    :param target: The group.
    """
    table = AccountingCostCenter
    old_name = _before(target, "name")
    if old_name is not None:
        _change(
            connection,
            table.group_id == target.id,
            table.books_id == target.books_id,
            table.name == old_name[:NAME_LENGTH],
            name=target.name[:NAME_LENGTH],
        )
    attributes = inspect(target).attrs
    if attributes.account_id.history.has_changes() or (
        attributes.accounting_books_id.history.has_changes()
    ):
        projects = select(PlanningProject.id).where(PlanningProject.group_id == target.id)
        _change(
            connection,
            or_(table.group_id == target.id, table.planning_project_id.in_(projects)),
            table.books_id != target.books_id,
            table.archived.is_(False),
            archived=True,
        )
        _ensure(connection, target)


def _project_changed(mapper, connection, target) -> None:  # noqa: ANN001
    """Follows a project that was renamed.

    :param mapper: Mapper of the class.
    :param connection: Connection of the flush.
    :param target: The project.
    """
    old_name = _before(target, "name")
    if old_name is not None:
        table = AccountingCostCenter
        _change(
            connection,
            table.planning_project_id == target.id,
            # The books of a club its group has left keep the name of that time
            table.books_id
            == select(Group.books_id).where(Group.id == target.group_id).scalar_subquery(),
            table.name == old_name,
            name=target.name,
        )


def _group_deleted(mapper, connection, target) -> None:  # noqa: ANN001
    """Archives the cost centers of a group that is deleted, and those of its projects.

    Before the row goes: the database empties the references to it (``ON DELETE SET NULL``), also
    those of proposals, which get a new number for the apps.

    :param mapper: Mapper of the class.
    :param connection: Connection of the flush.
    :param target: The group.
    """
    table = AccountingCostCenter
    projects = select(PlanningProject.id).where(PlanningProject.group_id == target.id)
    _change(
        connection,
        or_(table.group_id == target.id, table.planning_project_id.in_(projects)),
        archived=True,
    )
    mark_naming(connection, AccountingProposal, "group_id", target.id)


def _project_deleted(mapper, connection, target) -> None:  # noqa: ANN001
    """Archives the cost center of a project that is deleted.

    :param mapper: Mapper of the class.
    :param connection: Connection of the flush.
    :param target: The project.
    """
    table = AccountingCostCenter
    _change(connection, table.planning_project_id == target.id, archived=True)


def _keep_old(target, value, oldvalue, initiator) -> None:  # noqa: ANN001
    """Does nothing itself: listening with ``active_history`` makes the old value known.

    Without it an object that was not read since the last commit has no old name, and ``_before``
    would take the change for none.

    :param target: The object.
    :param value: The new value.
    :param oldvalue: The value before.
    :param initiator: What set it.
    """


for column in (Group.name, Group.account_id, Group.accounting_books_id, PlanningProject.name):
    event.listen(column, "set", _keep_old, active_history=True)
event.listen(Group, "after_insert", _group_added)
event.listen(Group, "after_update", _group_changed)
event.listen(Group, "before_delete", _group_deleted)
event.listen(PlanningProject, "after_update", _project_changed)
event.listen(PlanningProject, "before_delete", _project_deleted)
