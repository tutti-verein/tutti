# SPDX-License-Identifier: AGPL-3.0-or-later
"""Maintenance of the value lists of the member records (#710): list, create, rename, sort, archive.

The lists (status, area, function, relation, later qualification) belong to the account, see
``models/register.py``. A value is chosen on a person's periods, so what happens to it matters:
renaming changes it everywhere (periods point at the id), archiving only hides it from new
choices, and deleting is allowed only while no period uses it. Areas may point at a group of the
account and functions at a role of one of its groups; both are checked against the account here so
a foreign id is "not found", never a link. Nothing here commits; the caller owns the transaction.
"""

import uuid
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from tutti.access import GroupContext
from tutti.i18n import _
from tutti.models import (
    Group,
    GroupRole,
    RegisterAreaPeriod,
    RegisterFunctionPeriod,
    RegisterHonour,
    RegisterPersonQualification,
    RegisterRelation,
    RegisterStatusPeriod,
    RegisterValue,
    ValueKind,
)
from tutti.modules.mitglieder.access import can_link_role
from tutti.modules.mitglieder.membership_sync import sync_value_people

# Length of ``RegisterValue.name``
MAX_NAME = 120
# The period tables that point at a value, by the kind they hold; relations are counted apart
PERIOD_MODELS = {
    ValueKind.STATUS: RegisterStatusPeriod,
    ValueKind.AREA: RegisterAreaPeriod,
    ValueKind.FUNCTION: RegisterFunctionPeriod,
}


class RegisterValueError(ValueError):
    """A change of a value list that is refused; the message is meant for the user."""

    def __init__(self, message: str, status: int) -> None:
        """Stores the message and the HTTP status the API answers with.

        :param message: German text for the user, empty for a plain 404.
        :param status: ``404`` (unknown value, group or role), ``409`` (name taken, value in use)
            or ``422`` (wrong input).
        """
        super().__init__(message)
        self.status = status


@dataclass(frozen=True)
class ValueRow:
    """A value with the number of periods that use it."""

    value: RegisterValue
    usage: int


def clean_name(name: str) -> str:
    """Trims a name and checks that something is left and that it fits.

    :param name: Text from the user.
    :return: The trimmed name.
    :raises RegisterValueError: 422 for an empty or too long name.
    """
    cleaned = name.strip()
    if not cleaned:
        raise RegisterValueError(_("Der Name darf nicht leer sein."), 422)
    if len(cleaned) > MAX_NAME:
        raise RegisterValueError(
            _("Der Name darf höchstens %(max)d Zeichen lang sein.") % {"max": MAX_NAME}, 422
        )
    return cleaned


def usage_counts(db: Session, value_ids: Iterable[uuid.UUID]) -> dict[uuid.UUID, int]:
    """Counts the periods and relations that use each value.

    :param db: Database session.
    :param value_ids: Values to count for.
    :return: Number of uses per value id; a value nobody uses is missing from the result.
    """
    ids = list(value_ids)
    counts: dict[uuid.UUID, int] = {}
    if not ids:
        return counts
    for model in PERIOD_MODELS.values():
        rows = db.execute(
            select(model.value_id, func.count())
            .where(model.value_id.in_(ids))
            .group_by(model.value_id)
        )
        for value_id, number in rows:
            counts[value_id] = counts.get(value_id, 0) + number
    # A relation kind is used by the relations between people (#716)
    rows = db.execute(
        select(RegisterRelation.kind_value_id, func.count())
        .where(RegisterRelation.kind_value_id.in_(ids))
        .group_by(RegisterRelation.kind_value_id)
    )
    for value_id, number in rows:
        counts[value_id] = counts.get(value_id, 0) + number
    # A function is used by the honours of the catalogue whose rule counts it (#717)
    rows = db.execute(
        select(RegisterHonour.function_value_id, func.count())
        .where(RegisterHonour.function_value_id.in_(ids))
        .group_by(RegisterHonour.function_value_id)
    )
    for value_id, number in rows:
        counts[value_id] = counts.get(value_id, 0) + number
    # A qualification is used by the qualifications of people (#718)
    rows = db.execute(
        select(RegisterPersonQualification.kind_value_id, func.count())
        .where(RegisterPersonQualification.kind_value_id.in_(ids))
        .group_by(RegisterPersonQualification.kind_value_id)
    )
    for value_id, number in rows:
        counts[value_id] = counts.get(value_id, 0) + number
    return counts


def list_values(
    db: Session, account_id: uuid.UUID, kind: ValueKind | None = None
) -> list[ValueRow]:
    """Lists the values of an account with their usage, archived ones included.

    :param db: Database session.
    :param account_id: The club.
    :param kind: Only this list, all lists when left out.
    :return: Rows ordered by kind, position and name.
    """
    query = select(RegisterValue).where(RegisterValue.account_id == account_id)
    if kind is not None:
        query = query.where(RegisterValue.kind == kind)
    values = list(
        db.scalars(query.order_by(RegisterValue.kind, RegisterValue.position, RegisterValue.name))
    )
    counts = usage_counts(db, (value.id for value in values))
    return [ValueRow(value, counts.get(value.id, 0)) for value in values]


def flush_checked(db: Session) -> None:
    """Flushes and turns a race against the database constraints into a refusal.

    The checks before only look; two requests at once can still pass them together. The unique
    index on the lower-cased name and the foreign keys of the periods have the last word.

    :param db: Database session.
    :raises RegisterValueError: 409 when the name was taken meanwhile or a period uses the value.
    """
    try:
        db.flush()
    except IntegrityError as error:
        db.rollback()
        raise RegisterValueError(
            _("Die Liste hat sich gerade geändert (Name vergeben oder Eintrag in Benutzung)."),
            409,
        ) from error


def find_value(db: Session, account_id: uuid.UUID, value_id: uuid.UUID) -> RegisterValue:
    """Loads a value of the account.

    :param db: Database session.
    :param account_id: The club.
    :param value_id: Id of the value.
    :return: The value.
    :raises RegisterValueError: 404 when the account has no such value.
    """
    value = db.get(RegisterValue, value_id)
    if value is None or value.account_id != account_id:
        raise RegisterValueError("", 404)
    return value


def _check_name_free(
    db: Session,
    account_id: uuid.UUID,
    kind: ValueKind,
    name: str,
    exclude_id: uuid.UUID | None = None,
) -> None:
    """Checks that no other value of the list has the name (ignoring case).

    :param db: Database session.
    :param account_id: The club.
    :param kind: The list.
    :param name: The wanted, trimmed name.
    :param exclude_id: The value being renamed.
    :raises RegisterValueError: 409 when the name is taken.
    """
    query = select(RegisterValue.id).where(
        RegisterValue.account_id == account_id,
        RegisterValue.kind == kind,
        func.lower(RegisterValue.name) == name.lower(),
    )
    if exclude_id is not None:
        query = query.where(RegisterValue.id != exclude_id)
    if db.scalar(query.limit(1)) is not None:
        raise RegisterValueError(_("Diesen Namen gibt es in der Liste schon."), 409)


def _check_links(
    db: Session,
    account_id: uuid.UUID,
    kind: ValueKind,
    group_id: uuid.UUID | None,
    role_id: uuid.UUID | None,
    ctx: GroupContext | None = None,
    current_role_id: uuid.UUID | None = None,
) -> None:
    """Checks the group and the role a value points at.

    :param db: Database session.
    :param account_id: The club.
    :param kind: The list of the value.
    :param group_id: Group of an area, ``None`` for none.
    :param role_id: Role of a function, ``None`` for none.
    :param ctx: Group context of the request; a role needs ``gruppe.rollen`` in its group when it
        is new on the value, ``None`` skips that check (seeds).
    :param current_role_id: Role the value points at now; keeping it needs no right.
    :raises RegisterValueError: 422 for a group on a kind other than area or a role on a kind
        other than function, 404 for a group or role of another account, 403 for a role of a
        group in which the user lacks ``gruppe.rollen``.
    """
    if group_id is not None:
        if kind != ValueKind.AREA:
            raise RegisterValueError(_("Nur ein Bereich kann auf eine Gruppe zeigen."), 422)
        group = db.get(Group, group_id)
        if group is None or group.account_id != account_id:
            raise RegisterValueError("", 404)
    if role_id is not None:
        if kind != ValueKind.FUNCTION:
            raise RegisterValueError(_("Nur eine Funktion kann auf eine Rolle zeigen."), 422)
        role = db.get(GroupRole, role_id)
        owner = db.get(Group, role.group_id) if role is not None else None
        if owner is None or owner.account_id != account_id:
            raise RegisterValueError("", 404)
        if ctx is not None and role_id != current_role_id and not can_link_role(db, ctx, role):
            raise RegisterValueError(
                _(
                    "Diese Rolle darfst du nicht verknüpfen: Dafür brauchst du in ihrer Gruppe "
                    "das Recht, Rollen und Rechte zu verwalten."
                ),
                403,
            )


def _relation_fields(
    kind: ValueKind, reverse_name: str | None, guardian: bool | None
) -> tuple[str, bool]:
    """Checks the two fields only a relation kind has.

    :param kind: The list of the value.
    :param reverse_name: Name from the other side, ``None`` or empty for the same name.
    :param guardian: Guardian flag.
    :return: The trimmed reverse name and the flag.
    :raises RegisterValueError: 422 for a text that is too long, or for either field on a value
        that is no relation kind.
    """
    reverse = (reverse_name or "").strip()
    if kind != ValueKind.RELATION:
        if reverse or guardian:
            raise RegisterValueError(
                _("Nur eine Beziehungsart hat einen Gegennamen und die Erziehungsberechtigung."),
                422,
            )
        return "", False
    if len(reverse) > MAX_NAME:
        raise RegisterValueError(
            _("Der Name darf höchstens %(max)d Zeichen lang sein.") % {"max": MAX_NAME}, 422
        )
    return reverse, bool(guardian)


def create_value(
    db: Session,
    account_id: uuid.UUID,
    kind: ValueKind,
    name: str,
    *,
    group_id: uuid.UUID | None = None,
    role_id: uuid.UUID | None = None,
    reverse_name: str | None = None,
    guardian: bool = False,
    ctx: GroupContext | None = None,
) -> RegisterValue:
    """Adds a value at the end of its list.

    :param db: Database session; flushed, not committed.
    :param account_id: The club.
    :param kind: The list.
    :param name: The name, unique within the list (ignoring case).
    :param group_id: Group of an area, only for the kind ``area``.
    :param role_id: Role of a function, only for the kind ``function``.
    :param reverse_name: The name seen from the other side, only for ``relation``; empty when both
        sides carry the same name.
    :param guardian: Whether person A of the relation is guardian of B, only for ``relation``.
    :param ctx: Group context of the request, for the right to link the role.
    :return: The new value.
    :raises RegisterValueError: 409 for a name in use, 422 for a bad name or link, 404 for a group
        or role of another account, 403 for a role the user may not link.
    """
    cleaned = clean_name(name)
    _check_links(db, account_id, kind, group_id, role_id, ctx)
    reverse = _relation_fields(kind, reverse_name, guardian)
    _check_name_free(db, account_id, kind, cleaned)
    last = db.scalar(
        select(func.max(RegisterValue.position)).where(
            RegisterValue.account_id == account_id, RegisterValue.kind == kind
        )
    )
    value = RegisterValue(
        account_id=account_id,
        kind=kind,
        name=cleaned,
        position=0 if last is None else last + 1,
        group_id=group_id,
        role_id=role_id,
        reverse_name=reverse[0],
        guardian=reverse[1],
    )
    db.add(value)
    flush_checked(db)
    return value


def update_value(
    db: Session,
    value: RegisterValue,
    changes: dict[str, Any],
    ctx: GroupContext | None = None,
) -> RegisterValue:
    """Changes a value: name, archived flag, group or role link, relation fields.

    Only the keys of ``changes`` are touched, so ``group_id: None`` removes a link while a key left
    out keeps it. Periods point at the id, so a new name shows everywhere at once.

    :param db: Database session; flushed, not committed.
    :param value: The value to change.
    :param changes: Any of ``name``, ``archived``, ``group_id``, ``role_id``, ``reverse_name``,
        ``guardian`` (the last two only for a relation kind).
    :param ctx: Group context of the request, for the right to link a role. Setting or changing
        the role needs ``gruppe.rollen`` in its group, removing it does not.
    :return: The value.
    :raises RegisterValueError: 409 for a name in use, 422 for a bad name or link, 404 for a group
        or role of another account, 403 for a role the user may not link.
    """
    if "name" in changes:
        cleaned = clean_name(changes["name"] or "")
        _check_name_free(db, value.account_id, value.kind, cleaned, exclude_id=value.id)
        value.name = cleaned
    _check_links(
        db,
        value.account_id,
        value.kind,
        changes.get("group_id"),
        changes.get("role_id"),
        ctx,
        value.role_id,
    )
    if "reverse_name" in changes or "guardian" in changes:
        value.reverse_name, value.guardian = _relation_fields(
            value.kind,
            changes.get("reverse_name", value.reverse_name),
            changes.get("guardian", value.guardian),
        )
    if "group_id" in changes:
        value.group_id = changes["group_id"]
    role_changed = "role_id" in changes and changes["role_id"] != value.role_id
    if "role_id" in changes:
        value.role_id = changes["role_id"]
    if changes.get("archived") is not None:
        value.archived = changes["archived"]
    flush_checked(db)
    if role_changed:
        # Whoever holds the function gets the new role and loses the old one (#714)
        sync_value_people(db, value)
    return value


def reorder_values(
    db: Session, account_id: uuid.UUID, kind: ValueKind, ids: Sequence[uuid.UUID]
) -> list[RegisterValue]:
    """Sets the order of a list: the named values first in that order, the rest after them.

    The order decides which running status is the main status, so it matters beyond display.

    :param db: Database session; flushed, not committed.
    :param account_id: The club.
    :param kind: The list.
    :param ids: Value ids in the new order; values not named keep their relative order at the end.
    :return: All values of the list in the new order.
    :raises RegisterValueError: 422 for an id named twice, 404 for an id that is no value of this
        list of the account.
    """
    if len(set(ids)) != len(ids):
        raise RegisterValueError(_("Ein Eintrag steht mehrfach in der Reihenfolge."), 422)
    values = list(
        db.scalars(
            select(RegisterValue)
            .where(RegisterValue.account_id == account_id, RegisterValue.kind == kind)
            .order_by(RegisterValue.position, RegisterValue.name)
        )
    )
    by_id = {value.id: value for value in values}
    if any(value_id not in by_id for value_id in ids):
        raise RegisterValueError("", 404)
    named = set(ids)
    ordered = [by_id[value_id] for value_id in ids] + [v for v in values if v.id not in named]
    for position, value in enumerate(ordered):
        value.position = position
    db.flush()
    return ordered


def delete_value(db: Session, value: RegisterValue) -> None:
    """Deletes a value that no period uses.

    :param db: Database session; flushed, not committed.
    :param value: The value to delete.
    :raises RegisterValueError: 409 with the number of periods while the value is in use.
    """
    used = usage_counts(db, [value.id]).get(value.id, 0)
    if used:
        raise RegisterValueError(
            _(
                "„%(name)s“ wird noch %(count)d-mal verwendet und kann nicht gelöscht werden. "
                "Archiviere den Eintrag stattdessen."
            )
            % {"name": value.name, "count": used},
            409,
        )
    db.delete(value)
    flush_checked(db)
