# SPDX-License-Identifier: AGPL-3.0-or-later
"""Custom fields of the card index (#716): definitions, values and who may see them.

A club adds fields of its own to the master sheet (a key number, "key handed out", a clothing
size). A field has a name (unique in the club, ignoring case), a kind (text, number, date, yes/no,
choice) and a visibility: ``lesen`` shows the values to everybody who may read the card index,
``bearbeiten`` only to who may edit it. The one place that decides this is ``list_fields``
(``include_restricted``) together with ``visible_field_ids``; the sheet, the API, the list filter
and the export ask them, never the table.

A value is stored as text in a fixed notation (``normalise``): numbers with a dot, dates as ISO
dates, yes/no as ``1``/``0``, a choice by its name. ``set_field_value`` is the single entry that
checks and writes one value (the later import of #722 maps "Kennung 1 bis 4" onto fields through
it), ``set_values`` writes several and records the change in the history of the person (the fact
only, never the values). Nothing here commits; the caller owns the transaction.
"""

import uuid
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any

from sqlalchemy import ColumnElement, exists, func, not_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from tutti.access import GroupContext
from tutti.date_limits import check_days
from tutti.error_codes import coded
from tutti.history.service import record_event
from tutti.i18n import _, format_day
from tutti.models import (
    FieldKind,
    FieldVisibility,
    RegisterField,
    RegisterFieldValue,
    RegisterPerson,
)
from tutti.modules.mitglieder.history import PERSON_KIND
from tutti.modules.mitglieder.own_list_notes import note_field
from tutti.modules.mitglieder.register import repeated_place

# Longest name and value, number of fields per club, and options per choice field
MAX_NAME = 120
MAX_VALUE = 500
MAX_FIELDS = 50
MAX_CHOICES = 50
# Start of the name of a refused value, followed by the id of its field
VALUES_KEY = "values."
# Spellings of yes and no a client may send for a yes/no field
_YES = {"1", "true", "yes", "ja", "on", "y"}
_NO = {"0", "false", "no", "nein", "off", "n"}


class RegisterFieldError(ValueError):
    """A change of a custom field or value that is refused; the message is meant for the user."""

    def __init__(
        self, message: str, status: int, field: str | None = None, *, api_code: str = ""
    ) -> None:
        """Stores the message and the HTTP status the API answers with.

        :param message: German text for the user, empty for a plain 404.
        :param status: ``404`` (unknown field or person), ``409`` (name taken, choice in use) or
            ``422`` (wrong input).
        :param field: Field of the request the message belongs to, a value of a person as
            ``values.<id>``; ``None`` when it is about none.
        :param api_code: Code for an app (``api/errors.py``), empty for the one of the status.
        """
        super().__init__(message)
        self.status = status
        self.field = field
        self.api_code = api_code


@dataclass(frozen=True)
class FieldRow:
    """A field with the number of values stored for it, as the admin page lists it."""

    field: RegisterField
    usage: int


@dataclass(frozen=True)
class FieldValueRow:
    """The value of one field for one person, as the sheet and the API show it.

    :param field: The field.
    :param value: Stored notation, ``None`` while the person has no value.
    :param display: The value as text for a page (yes/no as "ja"/"nein", dates like the language).
    """

    field: RegisterField
    value: str | None
    display: str


def list_fields(
    db: Session, account_id: uuid.UUID, *, include_restricted: bool
) -> list[RegisterField]:
    """Lists the custom fields of a club in their order.

    :param db: Database session.
    :param account_id: The club.
    :param include_restricted: Also the fields with the visibility ``bearbeiten``; ``False`` for
        everybody who may only read the card index and for "Meine Daten".
    :return: The fields by position and name.
    """
    query = select(RegisterField).where(RegisterField.account_id == account_id)
    if not include_restricted:
        query = query.where(RegisterField.visibility == FieldVisibility.READ)
    return list(db.scalars(query.order_by(RegisterField.position, RegisterField.name)))


def usage_counts(db: Session, field_ids: Iterable[uuid.UUID]) -> dict[uuid.UUID, int]:
    """Counts the stored values of fields.

    :param db: Database session.
    :param field_ids: The fields.
    :return: Number of values by field id; unused fields are missing.
    """
    ids = list(field_ids)
    if not ids:
        return {}
    rows = db.execute(
        select(RegisterFieldValue.field_id, func.count())
        .where(RegisterFieldValue.field_id.in_(ids))
        .group_by(RegisterFieldValue.field_id)
    )
    return {field_id: count for field_id, count in rows}


def field_rows(db: Session, account_id: uuid.UUID) -> list[FieldRow]:
    """Lists all fields of a club with their usage, for the admin page and the setup API.

    :param db: Database session.
    :param account_id: The club.
    :return: Rows in order.
    """
    fields = list_fields(db, account_id, include_restricted=True)
    used = usage_counts(db, [f.id for f in fields])
    return [FieldRow(f, used.get(f.id, 0)) for f in fields]


def find_field(
    db: Session, account_id: uuid.UUID, field_id: uuid.UUID, *, include_restricted: bool = True
) -> RegisterField:
    """Loads a field of the club.

    :param db: Database session.
    :param account_id: The club.
    :param field_id: Id of the field.
    :param include_restricted: ``False`` lets a restricted field count as unknown for a reader.
    :return: The field.
    :raises RegisterFieldError: 404 for an unknown field, one of another club, or a restricted
        one when ``include_restricted`` is ``False``.
    """
    field = db.get(RegisterField, field_id)
    if (
        field is None
        or field.account_id != account_id
        or (not include_restricted and field.visibility != FieldVisibility.READ)
    ):
        raise RegisterFieldError("", 404)
    return field


def _clean_name(db: Session, account_id: uuid.UUID, name: str, exclude: uuid.UUID | None) -> str:
    """Trims a field name and checks that no other field of the club has it.

    :param db: Database session.
    :param account_id: The club.
    :param name: The wanted name.
    :param exclude: The field being renamed.
    :return: The trimmed name.
    :raises RegisterFieldError: 422 for an empty or long name, 409 for a taken one.
    """
    cleaned = name.strip()
    if not cleaned or len(cleaned) > MAX_NAME:
        raise RegisterFieldError(
            _("Der Name muss 1 bis %(max)d Zeichen haben.") % {"max": MAX_NAME}, 422, "name"
        )
    query = select(RegisterField.id).where(
        RegisterField.account_id == account_id,
        func.lower(RegisterField.name) == cleaned.lower(),
    )
    if exclude is not None:
        query = query.where(RegisterField.id != exclude)
    if db.scalar(query.limit(1)) is not None:
        raise RegisterFieldError(
            _("Dieses Feld gibt es schon."), 409, "name", api_code="already_exists"
        )
    return cleaned


def clean_choices(kind: FieldKind, choices: Sequence[str]) -> list[str]:
    """Checks the options of a choice field; other kinds have none.

    :param kind: Kind of the field.
    :param choices: The options as entered.
    :return: The trimmed options in order; empty for every kind but ``choice``.
    :raises RegisterFieldError: 422 for a choice field without options, an option that is too
        long, named twice (ignoring case) or too many options.
    """
    if kind != FieldKind.CHOICE:
        return []
    cleaned: list[str] = []
    for place, entry in enumerate(choices):
        option = entry.strip()
        if not option:
            continue
        if len(option) > MAX_NAME:
            raise RegisterFieldError(
                _("Eine Auswahl ist zu lang (höchstens %(max)d Zeichen).") % {"max": MAX_NAME},
                422,
                f"choices.{place}",
            )
        if option.lower() in {each.lower() for each in cleaned}:
            raise RegisterFieldError(
                _("Die Auswahl „%(name)s“ steht doppelt.") % {"name": option},
                422,
                f"choices.{place}",
            )
        cleaned.append(option)
    if not cleaned:
        raise RegisterFieldError(_("Eine Auswahl braucht mindestens eine Option."), 422, "choices")
    if len(cleaned) > MAX_CHOICES:
        raise RegisterFieldError(
            _("Höchstens %(max)d Optionen.") % {"max": MAX_CHOICES}, 422, "choices"
        )
    return cleaned


def create_field(
    db: Session,
    account_id: uuid.UUID,
    name: str,
    kind: FieldKind,
    *,
    choices: Sequence[str] = (),
    visibility: FieldVisibility = FieldVisibility.READ,
) -> RegisterField:
    """Adds a custom field at the end of the list.

    :param db: Database session; flushed, not committed.
    :param account_id: The club.
    :param name: Name, unique in the club ignoring case.
    :param kind: Kind of the values; it cannot be changed later.
    :param choices: Options of a ``choice`` field.
    :param visibility: Who sees the values.
    :return: The new field.
    :raises RegisterFieldError: 422 for bad input or more than ``MAX_FIELDS`` fields, 409 for a
        taken name.
    """
    cleaned = _clean_name(db, account_id, name, None)
    options = clean_choices(kind, choices)
    last = db.scalar(
        select(func.max(RegisterField.position)).where(RegisterField.account_id == account_id)
    )
    count = db.scalar(
        select(func.count())
        .select_from(RegisterField)
        .where(RegisterField.account_id == account_id)
    )
    if (count or 0) >= MAX_FIELDS:
        raise coded(
            RegisterFieldError(
                _("Höchstens %(max)d eigene Felder.") % {"max": MAX_FIELDS}, 422, "name"
            ),
            "limit_reached",
        )
    field = RegisterField(
        account_id=account_id,
        name=cleaned,
        kind=kind,
        choices=options,
        visibility=visibility,
        position=(last + 1) if last is not None else 0,
    )
    try:
        with db.begin_nested():
            db.add(field)
    except IntegrityError as error:
        raise RegisterFieldError(
            _("Dieses Feld gibt es schon."), 409, "name", api_code="already_exists"
        ) from error
    return field


def update_field(db: Session, field: RegisterField, changes: Mapping[str, Any]) -> RegisterField:
    """Renames a field, changes its options or its visibility; the kind stays.

    :param db: Database session; flushed, not committed.
    :param field: The field.
    :param changes: Any of ``name``, ``choices`` (a choice field only) and ``visibility``; a
        ``kind`` that differs from the stored one is refused, because the values would not fit.
    :return: The field.
    :raises RegisterFieldError: 422 for bad input or a changed kind, 409 for a taken name or an
        option that values still use.
    """
    if "kind" in changes and changes["kind"] is not None and changes["kind"] != field.kind:
        raise RegisterFieldError(
            _("Die Art eines Feldes lässt sich nicht ändern. Lege ein neues Feld an."), 422, "kind"
        )
    if changes.get("name") is not None:
        field.name = _clean_name(db, field.account_id, changes["name"], field.id)
    if changes.get("visibility") is not None:
        field.visibility = FieldVisibility(changes["visibility"])
    if changes.get("choices") is not None and field.kind == FieldKind.CHOICE:
        options = clean_choices(field.kind, changes["choices"])
        removed = [each for each in field.choices if each not in options]
        if removed:
            used = db.scalar(
                select(func.count())
                .select_from(RegisterFieldValue)
                .where(
                    RegisterFieldValue.field_id == field.id, RegisterFieldValue.value.in_(removed)
                )
            )
            if used:
                raise RegisterFieldError(
                    _("Eine entfernte Option wird noch benutzt (%(num)d Werte).") % {"num": used},
                    409,
                    "choices",
                    api_code="in_use",
                )
        field.choices = options
    try:
        with db.begin_nested():
            db.flush()
    except IntegrityError as error:
        raise RegisterFieldError(
            _("Dieses Feld gibt es schon."), 409, "name", api_code="already_exists"
        ) from error
    return field


def delete_field(db: Session, field: RegisterField) -> int:
    """Deletes a field with all its values.

    The values go without a trace in the history of each person: the dialog asks first and names
    how many values are lost, and a history event per person would hold nothing but "fields
    changed". The values themselves are never part of the history anyway.

    :param db: Database session; flushed, not committed.
    :param field: The field.
    :return: How many values went with it.
    """
    removed = usage_counts(db, [field.id]).get(field.id, 0)
    note_field(db, field)
    db.delete(field)
    db.flush()
    return removed


def reorder_fields(db: Session, account_id: uuid.UUID, ids: Sequence[uuid.UUID]) -> None:
    """Sets the order of the fields; fields not named follow in their old order.

    :param db: Database session; flushed, not committed.
    :param account_id: The club.
    :param ids: Field ids in the new order.
    :raises RegisterFieldError: 404 for an id that is no field of the club, 422 for an id named
        twice.
    """
    current = list_fields(db, account_id, include_restricted=True)
    known = {field.id: field for field in current}
    if (place := repeated_place(ids)) is not None:
        raise RegisterFieldError(
            _("Ein Feld steht doppelt in der Reihenfolge."), 422, f"ids.{place}"
        )
    if any(each not in known for each in ids):
        raise RegisterFieldError("", 404)
    ordered = [known[each] for each in ids] + [f for f in current if f.id not in set(ids)]
    for position, field in enumerate(ordered):
        field.position = position
    db.flush()


def normalise(field: RegisterField, raw: Any) -> str | None:
    """Checks a value against the kind of its field and brings it into the stored notation.

    :param field: The field.
    :param raw: The value as entered: text, a number, a date, a bool; ``None`` or blank text
        means "no value".
    :return: The stored notation, ``None`` for "no value".
    :raises RegisterFieldError: 422 for a value that does not fit the kind or is too long, with
        ``values.<id>`` as its field.
    """
    wrong = f"{VALUES_KEY}{field.id}"
    if raw is None:
        return None
    if isinstance(raw, bool):
        raw = "1" if raw else "0"
    elif isinstance(raw, date):
        raw = raw.isoformat()
    text = str(raw).strip()
    if not text:
        return None
    if len(text) > MAX_VALUE:
        raise RegisterFieldError(
            _("%(field)s ist zu lang (höchstens %(max)d Zeichen).")
            % {"field": field.name, "max": MAX_VALUE},
            422,
            wrong,
        )
    if field.kind == FieldKind.NUMBER:
        try:
            number = Decimal(text.replace(",", "."))
        except InvalidOperation:
            number = None
        if number is None or not number.is_finite() or abs(number) >= Decimal(10) ** 12:
            raise RegisterFieldError(
                _("%(field)s braucht eine Zahl.") % {"field": field.name}, 422, wrong
            )
        return format(number.normalize(), "f")
    if field.kind == FieldKind.DATE:
        try:
            return date.fromisoformat(text).isoformat()
        except ValueError:
            raise RegisterFieldError(
                _("%(field)s braucht ein Datum.") % {"field": field.name}, 422, wrong
            ) from None
    if field.kind == FieldKind.BOOL:
        if text.lower() in _YES:
            return "1"
        if text.lower() in _NO:
            return "0"
        raise RegisterFieldError(
            _("%(field)s braucht ja oder nein.") % {"field": field.name}, 422, wrong
        )
    if field.kind == FieldKind.CHOICE:
        for option in field.choices:
            if option.lower() == text.lower():
                return option
        raise RegisterFieldError(
            _("%(field)s kennt die Auswahl „%(value)s“ nicht.")
            % {"field": field.name, "value": text},
            422,
            wrong,
        )
    return text


def display_value(field: RegisterField, stored: str | None) -> str:
    """Writes a stored value the way a page shows it.

    :param field: The field.
    :param stored: Stored notation or ``None``.
    :return: Yes/no as "ja"/"nein", a date the way the language writes it, anything else as
        stored; empty for none.
    """
    if not stored:
        return ""
    if field.kind == FieldKind.BOOL:
        return str(_("ja") if stored == "1" else _("nein"))
    if field.kind == FieldKind.DATE:
        return format_day(date.fromisoformat(stored))
    return stored


def set_field_value(db: Session, person: RegisterPerson, field: RegisterField, raw: Any) -> bool:
    """Checks and writes one value of one field of a person; an empty value deletes it.

    The field must belong to the club of the person. Visibility is no business of this function:
    the caller decides who may write.

    :param db: Database session; flushed, not committed.
    :param person: The person.
    :param field: The field.
    :param raw: The value as entered, see ``normalise``.
    :return: ``True`` when the stored value changed.
    :raises RegisterFieldError: 404 for a field of another club, 422 for a value that does not fit.
    """
    if field.account_id != person.account_id:
        raise RegisterFieldError("", 404)
    stored = normalise(field, raw)
    row = db.scalar(
        select(RegisterFieldValue).where(
            RegisterFieldValue.person_id == person.id, RegisterFieldValue.field_id == field.id
        )
    )
    if stored is None:
        if row is None:
            return False
        db.delete(row)
        db.flush()
        return True
    if row is None:
        db.add(RegisterFieldValue(person_id=person.id, field_id=field.id, value=stored))
        db.flush()
        return True
    if row.value == stored:
        return False
    row.value = stored
    db.flush()
    return True


def _check_value(field: RegisterField, raw: Any, stored: str | None) -> None:
    """Checks a new value of a field without writing it.

    :param field: The field.
    :param raw: The value as entered, see ``normalise``.
    :param stored: What the person has now; an unchanged day is never refused.
    :raises RegisterFieldError: 422 for a value that does not fit or a day of a year that cannot be
        meant.
    """
    value = normalise(field, raw)
    if field.kind == FieldKind.DATE and value is not None and value != stored:
        # Historic: only the club knows what its own field is about, e.g. a day long ago
        check_days(
            lambda text, _name: RegisterFieldError(
                f"{field.name}: {text}", 422, f"{VALUES_KEY}{field.id}"
            ),
            historic=True,
            value=date.fromisoformat(value),
        )


def set_values(
    db: Session,
    ctx: GroupContext,
    person: RegisterPerson,
    values: Mapping[uuid.UUID, Any],
) -> int:
    """Writes the values of several fields of a person and records the change.

    All values are checked before the first is written, so a refusal changes nothing.

    :param db: Database session; flushed, not committed.
    :param ctx: Group context of the request (its group owns the history event).
    :param person: The person.
    :param values: New value by field id; ``None`` or blank empties a value, fields left out stay.
    :return: How many values changed.
    :raises RegisterFieldError: 404 for a field of another club, 422 for a value that does not fit,
        with ``values.<id>`` as its field like in the request of the API.
    """
    found = {
        field.id: field
        for field in db.scalars(
            select(RegisterField).where(
                RegisterField.account_id == person.account_id, RegisterField.id.in_(list(values))
            )
        )
    }
    if len(found) != len(values):
        raise RegisterFieldError("", 404)
    current = {
        row.field_id: row.value
        for row in db.scalars(
            select(RegisterFieldValue).where(
                RegisterFieldValue.person_id == person.id,
                RegisterFieldValue.field_id.in_(list(values)),
            )
        )
    }
    for field_id, raw in values.items():
        _check_value(found[field_id], raw, current.get(field_id))
    changed = sum(
        set_field_value(db, person, found[field_id], raw) for field_id, raw in values.items()
    )
    if changed:
        record_event(
            db,
            group_id=ctx.group.id,
            kind=PERSON_KIND,
            object_id=person.id,
            event="updated",
            data={"fields": [None, None]},
        )
        db.flush()
    return changed


def sheet_values(
    db: Session, person: RegisterPerson, *, include_restricted: bool
) -> list[FieldValueRow]:
    """Lists the fields a viewer sees for a person with the stored values, empty ones included.

    :param db: Database session.
    :param person: The person.
    :param include_restricted: ``True`` for who may edit the card index; ``False`` hides the
        fields with the visibility ``bearbeiten``.
    :return: One row per visible field in order; ``value`` is ``None`` without a stored value.
    """
    rows = sheet_values_of(
        db, person.account_id, [person.id], include_restricted=include_restricted
    )
    return rows[person.id]


def sheet_values_of(
    db: Session,
    account_id: uuid.UUID,
    person_ids: Sequence[uuid.UUID],
    *,
    include_restricted: bool,
) -> dict[uuid.UUID, list[FieldValueRow]]:
    """Lists the fields of several people of a club like ``sheet_values``, with two queries.

    :param db: Database session.
    :param account_id: The club, all people belong to it.
    :param person_ids: The people.
    :param include_restricted: As in ``sheet_values``.
    :return: Per person one row per visible field in order.
    """
    fields = list_fields(db, account_id, include_restricted=include_restricted)
    stored: dict[tuple[uuid.UUID, uuid.UUID], str] = {}
    if fields:
        for person_id, field_id, value in db.execute(
            select(
                RegisterFieldValue.person_id, RegisterFieldValue.field_id, RegisterFieldValue.value
            ).where(
                RegisterFieldValue.person_id.in_(person_ids),
                RegisterFieldValue.field_id.in_([f.id for f in fields]),
            )
        ):
            stored[person_id, field_id] = value
    return {
        person_id: [
            FieldValueRow(
                field,
                stored.get((person_id, field.id)),
                display_value(field, stored.get((person_id, field.id))),
            )
            for field in fields
        ]
        for person_id in person_ids
    }


def filter_clause(field: RegisterField, raw: Any) -> ColumnElement[bool]:
    """Builds the condition of the list filter "field equals value".

    Text compares ignoring case, "no" of a yes/no field also holds for people without a value.

    :param field: The field to filter by; the caller has checked that the viewer may see it.
    :param raw: The wanted value as entered.
    :return: A condition on ``RegisterPerson``.
    :raises RegisterFieldError: 422 for a missing or unfitting value.
    """
    wanted = normalise(field, raw)
    if wanted is None:
        raise RegisterFieldError(_("Zum Filtern fehlt der Wert."), 422, "field_value")
    base = (
        RegisterFieldValue.person_id == RegisterPerson.id,
        RegisterFieldValue.field_id == field.id,
    )
    if field.kind == FieldKind.BOOL and wanted == "0":
        return not_(exists().where(*base, RegisterFieldValue.value == "1"))
    if field.kind == FieldKind.TEXT:
        return exists().where(*base, func.lower(RegisterFieldValue.value) == wanted.lower())
    return exists().where(*base, RegisterFieldValue.value == wanted)
