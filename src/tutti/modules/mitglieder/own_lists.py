# SPDX-License-Identifier: AGPL-3.0-or-later
"""The lists a club makes for itself (#1439): what is stored, and who may change it.

A list belongs to the club, so every group of the account with the module sees the same ones. It
holds a name, the columns in their order, the filters of the member list with the age and the month
of birth on top, the order, a grouping and the direction of the paper. People are never stored,
``own_list_table.py`` looks for them whenever the list is opened.

Making, changing, copying and deleting needs ``mitglieder.bearbeiten``, opening
``mitglieder.lesen``; the routes check it. Bank data and the memo are no columns. ``ListViewer``
tells what else a reader may see: a custom field only for editors, and the filter for missing
mandates only with the fees right. ``findings`` names what a list lacks for a reader, because the
value or field is gone or not theirs to see. A list whose filter is concerned shows nobody: without
the filter it would show people it was never meant for.

Nothing here commits; the caller owns the transaction.
"""

import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from babel.dates import get_month_names
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from tutti.access import GroupContext
from tutti.error_codes import coded, passed_on
from tutti.i18n import _, _l, current_language
from tutti.models import (
    Instrument,
    ListColumnKind,
    ListGrouping,
    RegisterField,
    RegisterOwnList,
    RegisterOwnListColumn,
    RegisterValue,
    ValueKind,
)
from tutti.modules.mitglieder import fields as custom_fields
from tutti.modules.mitglieder.access import FEES, WRITE
from tutti.modules.mitglieder.people import Incomplete, RegisterPersonError, incomplete_filter

# Longest texts, the columns of the table
MAX_NAME = 120
MAX_DESCRIPTION = 500
MAX_QUERY = 200
MAX_LABEL = 120
# Lists of a club, and columns that still fit a sheet of paper
MAX_LISTS = 100
MAX_COLUMNS = 15
MAX_AGE = 150
# Sort keys; a leading "-" reverses the order
SORTS = {
    "name": _l("Name"),
    "number": _l("Nummer"),
    "city": _l("Ort"),
    "status": _l("Status"),
    "age": _l("Alter"),
    "birthday": _l("Geburtstag im Jahr"),
}
COLUMN_LABELS = {
    ListColumnKind.NUMBER: _l("Nummer"),
    ListColumnKind.NAME: _l("Name"),
    ListColumnKind.FIRST_NAME: _l("Vorname"),
    ListColumnKind.LAST_NAME: _l("Nachname"),
    ListColumnKind.STREET: _l("Straße"),
    ListColumnKind.POSTAL_CODE: _l("PLZ"),
    ListColumnKind.CITY: _l("Ort"),
    ListColumnKind.BIRTHDAY: _l("Geburtsdatum"),
    ListColumnKind.AGE: _l("Alter"),
    ListColumnKind.MOBILE: _l("Mobil"),
    ListColumnKind.PHONE: _l("Telefon"),
    ListColumnKind.EMAIL: _l("E-Mail"),
    ListColumnKind.STATUS: _l("Status"),
    ListColumnKind.AREAS: _l("Bereiche"),
    ListColumnKind.FUNCTIONS: _l("Funktionen"),
    ListColumnKind.INSTRUMENTS: _l("Instrumente"),
    ListColumnKind.JOINED: _l("Eintritt"),
    ListColumnKind.MEMBER_YEARS: _l("Mitgliedsjahre"),
    ListColumnKind.FIELD: _l("Eigenes Feld"),
    ListColumnKind.BLANK: _l("Leere Spalte"),
}
GROUPING_LABELS = {
    ListGrouping.AREA: _l("Bereich"),
    ListGrouping.STATUS: _l("Status"),
    ListGrouping.FUNCTION: _l("Funktion"),
    ListGrouping.INSTRUMENT: _l("Instrument"),
    ListGrouping.CITY: _l("Ort"),
}
INCOMPLETE_LABELS = {
    Incomplete.ANY: _l("Kontakt oder Mandat fehlt"),
    Incomplete.CONTACTS: _l("Ohne Kontaktdaten"),
    Incomplete.MANDATE: _l("Lastschrift ohne Mandat"),
}
# The filters that refer to something with a name, with their labels
FILTERS = {
    "status": _l("Status"),
    "area": _l("Bereich"),
    "function": _l("Funktion"),
    "instrument": _l("Instrument"),
    "field": _l("Eigenes Feld"),
}
_VALUE_FILTERS = {
    "status": ValueKind.STATUS,
    "area": ValueKind.AREA,
    "function": ValueKind.FUNCTION,
}
_FLAGS = ("unguarded", "former", "landscape")
_NAME_INDEX = "uq_register_own_lists_account_name"


class OwnListError(ValueError):
    """A change of a list that is refused; the message is meant for the user."""

    def __init__(
        self, message: str, status: int, field: str | None = None, *, api_code: str = ""
    ) -> None:
        """Stores the message and the HTTP status the API answers with.

        :param message: German text for the user, empty for a plain 404.
        :param status: ``403`` (a filter that needs another right), ``404`` (unknown list), ``409``
            (name taken) or ``422`` (wrong input).
        :param field: Field of the request the message belongs to, a column as
            ``columns.<place>.label`` or ``columns.<place>.field_id``.
        :param api_code: Code for an app (``api/errors.py``), empty for the one of the status.
        """
        super().__init__(message)
        self.status = status
        self.field = field
        self.api_code = api_code


@dataclass(frozen=True)
class ListViewer:
    """What somebody who opens or changes a list may see.

    :param restricted: Also the custom fields with the visibility ``bearbeiten``.
    :param fees: Who lacks a mandate.
    """

    restricted: bool
    fees: bool


@dataclass(frozen=True)
class ColumnSpec:
    """A column as somebody chooses it.

    :param kind: What it shows.
    :param field_id: The custom field, only for the kind ``field``.
    :param label: The heading, only for an empty column.
    """

    kind: ListColumnKind
    field_id: uuid.UUID | None = None
    label: str = ""


@dataclass(frozen=True)
class Findings:
    """What a list lacks for a reader.

    :param texts: One sentence per missing filter or column.
    :param blocked: Whether a filter is concerned, so the list shows nobody.
    :param gone_filters: Keys of ``FILTERS`` whose value or field was deleted.
    :param columns: The columns the reader gets, in order.
    :param field: The custom field of the filter, ``None`` without one or when it is missing.
    :param names: Today's names of the custom fields the reader sees, by id.
    """

    texts: tuple[str, ...]
    blocked: bool
    gone_filters: frozenset[str]
    columns: tuple[RegisterOwnListColumn, ...]
    field: RegisterField | None
    names: Mapping[uuid.UUID | None, str]


def month_names() -> list[str]:
    """Names the months in the current language.

    :return: The twelve names, January first.
    """
    names = get_month_names("wide", context="stand-alone", locale=current_language())
    return [names[month] for month in range(1, 13)]


def viewer_of(ctx: GroupContext) -> ListViewer:
    """Reads the rights that decide what a list shows.

    :param ctx: Group context of the request.
    :return: The viewer.
    """
    return ListViewer(restricted=ctx.can(WRITE), fees=ctx.can(FEES))


def all_lists(db: Session, account_id: uuid.UUID) -> list[RegisterOwnList]:
    """Lists what the club made, by name.

    :param db: Database session.
    :param account_id: The club.
    :return: The lists.
    """
    return list(
        db.scalars(
            select(RegisterOwnList)
            .where(RegisterOwnList.account_id == account_id)
            .order_by(func.lower(RegisterOwnList.name), RegisterOwnList.id)
        )
    )


def find_list(db: Session, account_id: uuid.UUID, list_id: uuid.UUID) -> RegisterOwnList:
    """Loads a list of the club.

    :param db: Database session.
    :param account_id: The club.
    :param list_id: Id of the list.
    :return: The list.
    :raises OwnListError: 404 when the club has no such list.
    """
    found = db.get(RegisterOwnList, list_id)
    if found is None or found.account_id != account_id:
        raise OwnListError("", 404)
    return found


def filter_field(db: Session, own: RegisterOwnList, viewer: ListViewer) -> RegisterField | None:
    """Loads the custom field a list filters by, as far as the reader sees it.

    :param db: Database session.
    :param own: The list.
    :param viewer: Who reads it.
    :return: The field, ``None`` without such a filter or when it is not theirs to see.
    """
    if own.field_id is None:
        return None
    try:
        return custom_fields.find_field(
            db, own.account_id, own.field_id, include_restricted=viewer.restricted
        )
    except custom_fields.RegisterFieldError:
        return None


def column_title(column: RegisterOwnListColumn, found: Findings) -> str:
    """Writes the heading of a column.

    :param column: One of the columns of ``found``.
    :param found: What the reader gets of the list.
    :return: Name of the custom field as it is now, the own heading of an empty column, or the
        usual one.
    """
    if column.kind == ListColumnKind.BLANK:
        return column.label
    if column.kind == ListColumnKind.FIELD:
        return found.names[column.field_id]
    return str(COLUMN_LABELS[column.kind])


def _findings_of_field(
    db: Session, own: RegisterOwnList, viewer: ListViewer
) -> tuple[RegisterField | None, str]:
    """Looks at the filter by a custom field.

    :param db: Database session.
    :param own: The list, with such a filter.
    :param viewer: Who opens it.
    :return: The field, or what is missing.
    """
    field = filter_field(db, own, viewer)
    if field is None:
        return None, _("Diese Liste filtert nach einem Feld, das du nicht sehen darfst.")
    try:
        custom_fields.filter_clause(field, own.field_value)
    except custom_fields.RegisterFieldError:
        # An option of a choice can be removed once nobody has it
        return None, _("Den Wert „{value}“ des Feldes „{name}“ gibt es nicht mehr.").format(
            value=own.field_value, name=field.name
        )
    return field, ""


def findings(db: Session, own: RegisterOwnList, viewer: ListViewer) -> Findings:
    """Looks for what a list names and the reader cannot get.

    :param db: Database session.
    :param own: The list.
    :param viewer: Who opens it.
    :return: The sentences for the reader, whether the list has to stay empty, and what is left.
    """
    texts = []
    gone = {
        key for key in FILTERS if getattr(own, f"{key}_name") and getattr(own, f"{key}_id") is None
    }
    for key in FILTERS:
        if key in gone:
            texts.append(
                _("Den Filter {kind} „{name}“ gibt es nicht mehr.").format(
                    kind=FILTERS[key], name=getattr(own, f"{key}_name")
                )
            )
    field = None
    if own.field_id is not None:
        field, missing = _findings_of_field(db, own, viewer)
        texts += [missing] if missing else []
    if own.incomplete in (Incomplete.ANY, Incomplete.MANDATE) and not viewer.fees:
        texts.append(
            _("Diese Liste filtert nach fehlenden Mandaten. Dafür fehlt dir das Recht „Beiträge“.")
        )
    blocked = bool(texts)
    visible = {
        each.id: each.name
        for each in custom_fields.list_fields(
            db, own.account_id, include_restricted=viewer.restricted
        )
    }
    columns = []
    hidden = 0
    for column in own.columns:
        if column.kind != ListColumnKind.FIELD or column.field_id in visible:
            columns.append(column)
        elif column.field_id is None:
            texts.append(
                _("Die Spalte „{name}“ fehlt, das Feld gibt es nicht mehr.").format(
                    name=column.label
                )
            )
        else:
            hidden += 1
    if hidden:
        texts.append(_("Spalten mit Feldern, die du nicht sehen darfst, fehlen."))
    return Findings(tuple(texts), blocked, frozenset(gone), tuple(columns), field, visible)


def filter_texts(db: Session, own: RegisterOwnList, found: Findings) -> list[str]:
    """Writes the filters of a list for people to read.

    :param db: Database session.
    :param own: The list.
    :param found: What the reader gets of it; what is missing is told there.
    :return: One text per filter, like "Bereich: Jugend"; empty without filters.
    """
    texts = [_("Suche: {text}").format(text=own.query)] if own.query else []
    for key in _VALUE_FILTERS:
        value_id = getattr(own, f"{key}_id")
        value = db.get(RegisterValue, value_id) if value_id is not None else None
        texts += [f"{FILTERS[key]}: {value.name}"] if value is not None else []
    if own.instrument_id is not None:
        instrument = db.get(Instrument, own.instrument_id)
        texts += [f"{FILTERS['instrument']}: {instrument.name}"] if instrument else []
    if found.field is not None:
        shown = custom_fields.display_value(found.field, own.field_value)
        texts.append(f"{found.field.name}: {shown}")
    if own.age_from is not None and own.age_to is not None:
        texts.append(_("Alter: {first} bis {last}").format(first=own.age_from, last=own.age_to))
    elif own.age_from is not None:
        texts.append(_("Alter: ab {first}").format(first=own.age_from))
    elif own.age_to is not None:
        texts.append(_("Alter: bis {last}").format(last=own.age_to))
    if own.birth_month is not None:
        texts.append(_("Geburtstag im {month}").format(month=month_names()[own.birth_month - 1]))
    if own.unguarded:
        texts.append(_("Nur Minderjährige ohne Erziehungsberechtigte"))
    if own.incomplete and not (own.incomplete != Incomplete.CONTACTS and found.blocked):
        texts.append(str(INCOMPLETE_LABELS[Incomplete(own.incomplete)]))
    if own.former:
        texts.append(_("Auch Ausgetretene und Verstorbene"))
    return texts


# ---- changes ------------------------------------------------------------------------------


def _text(value: Any, limit: int, label: str, field: str) -> str:
    """Trims a text and checks its length.

    :param value: The text.
    :param limit: Most characters.
    :param label: What the text is, for the message.
    :param field: Name of the field.
    :return: The trimmed text.
    :raises OwnListError: 422 when it is too long.
    """
    text = str(value or "").strip()
    if len(text) > limit:
        raise OwnListError(
            _("%(field)s ist zu lang (höchstens %(max)d Zeichen).")
            % {"field": label, "max": limit},
            422,
            field,
        )
    return text


def _name(db: Session, own: RegisterOwnList, value: Any) -> str:
    """Checks the name of a list.

    :param db: Database session.
    :param own: The list, new or stored.
    :param value: The wanted name.
    :return: The trimmed name.
    :raises OwnListError: 422 for an empty or long name, 409 for a taken one.
    """
    name = _text(value, MAX_NAME, _("Name"), "name")
    if not name:
        raise OwnListError(_("Bitte einen Namen eingeben."), 422, "name")
    taken = db.scalar(
        select(RegisterOwnList.id)
        .where(
            RegisterOwnList.account_id == own.account_id,
            func.lower(RegisterOwnList.name) == func.lower(name),
            RegisterOwnList.id != own.id,
        )
        .limit(1)
    )
    if taken is not None:
        raise _name_taken()
    return name


def _name_taken() -> OwnListError:
    """Builds the refusal of a name another list of the club has.

    :return: The error, 409.
    """
    return OwnListError(
        _("Eine Liste mit diesem Namen gibt es schon."), 409, "name", api_code="already_exists"
    )


def _set_reference(db: Session, own: RegisterOwnList, key: str, wanted: uuid.UUID | None) -> None:
    """Sets the filter by a status, an area, a function or an instrument.

    :param db: Database session.
    :param own: The list.
    :param key: Key of ``FILTERS``.
    :param wanted: Id of the value, ``None`` takes the filter away.
    :raises OwnListError: 422 for a value the club does not have.
    """
    name = ""
    if wanted is not None:
        if key == "instrument":
            found = db.get(Instrument, wanted)
        else:
            found = db.get(RegisterValue, wanted)
            if found is not None and (
                found.account_id != own.account_id or found.kind != _VALUE_FILTERS[key]
            ):
                found = None
        if found is None:
            raise OwnListError(_("Diese Auswahl gibt es nicht."), 422, f"{key}_id")
        name = found.name
    setattr(own, f"{key}_id", wanted)
    setattr(own, f"{key}_name", name)


def _set_field_filter(
    db: Session, own: RegisterOwnList, changes: Mapping[str, Any], viewer: ListViewer
) -> None:
    """Sets the filter "custom field equals value".

    :param db: Database session.
    :param own: The list.
    :param changes: With ``field_id``, ``field_value`` or both.
    :param viewer: Who changes the list.
    :raises OwnListError: 422 for an unknown field or a value that does not fit it.
    """
    wanted = changes.get("field_id", own.field_id)
    if wanted is None:
        if "field_id" in changes:
            own.field_id, own.field_name, own.field_value = None, "", ""
        elif changes.get("field_value"):
            raise OwnListError(_("Bitte zuerst das Feld wählen."), 422, "field_id")
        return
    try:
        field = custom_fields.find_field(
            db, own.account_id, wanted, include_restricted=viewer.restricted
        )
    except custom_fields.RegisterFieldError as error:
        raise OwnListError(_("Dieses Feld gibt es nicht."), 422, "field_id") from error
    try:
        value = custom_fields.normalise(field, changes.get("field_value", own.field_value))
    except custom_fields.RegisterFieldError as error:
        raise OwnListError(str(error), 422, "field_value") from error
    if value is None:
        raise OwnListError(_("Zum Filtern fehlt der Wert."), 422, "field_value")
    own.field_id, own.field_name, own.field_value = field.id, field.name, value


def _set_incomplete(own: RegisterOwnList, value: Any, viewer: ListViewer) -> None:
    """Sets the filter for people who lack something.

    :param own: The list.
    :param value: One of ``Incomplete``; empty takes the filter away.
    :param viewer: Who changes the list.
    :raises OwnListError: 422 for anything else, 403 for the mandates without the fees right.
    """
    wanted = str(value or "")
    if wanted == own.incomplete:
        return
    try:
        chosen = Incomplete(wanted) if wanted else None
        if chosen == Incomplete.ANY and not viewer.fees:
            # The member list narrows it down, a stored list must mean the same for everybody
            chosen = Incomplete.MANDATE
        incomplete_filter(chosen, sees_fees=viewer.fees)
    except RegisterPersonError as error:
        raise passed_on(OwnListError(str(error), error.status, "incomplete"), error) from error
    except ValueError as error:
        raise OwnListError(_("Diese Auswahl gibt es nicht."), 422, "incomplete") from error
    own.incomplete = wanted


def _set_ages(own: RegisterOwnList, changes: Mapping[str, Any]) -> None:
    """Sets the age range and the month of birth.

    :param own: The list.
    :param changes: The changes.
    :raises OwnListError: 422 for a number out of range or a range that ends before it begins.
    """
    for key in ("age_from", "age_to"):
        if key in changes:
            value = changes[key]
            if value is not None and not 0 <= value <= MAX_AGE:
                raise OwnListError(
                    _("Das Alter muss zwischen 0 und %(max)d liegen.") % {"max": MAX_AGE}, 422, key
                )
            setattr(own, key, value)
    if own.age_from is not None and own.age_to is not None and own.age_to < own.age_from:
        raise OwnListError(
            _("„Alter bis“ darf nicht kleiner sein als „Alter von“."),
            422,
            "age_to" if "age_to" in changes else "age_from",
        )
    if "birth_month" in changes:
        month = changes["birth_month"]
        if month is not None and not 1 <= month <= 12:
            raise OwnListError(_("Diesen Monat gibt es nicht."), 422, "birth_month")
        own.birth_month = month


def _set_order(own: RegisterOwnList, changes: Mapping[str, Any]) -> None:
    """Sets the sort key and the grouping.

    :param own: The list.
    :param changes: The changes.
    :raises OwnListError: 422 for an unknown key.
    """
    if changes.get("sort") is not None:
        if str(changes["sort"]).removeprefix("-") not in SORTS:
            raise OwnListError(_("Unbekannte Sortierung."), 422, "sort")
        own.sort = changes["sort"]
    if "group_by" in changes:
        try:
            own.group_by = ListGrouping(changes["group_by"]) if changes["group_by"] else None
        except ValueError as error:
            raise OwnListError(_("Diese Auswahl gibt es nicht."), 422, "group_by") from error


def _columns(
    db: Session, own: RegisterOwnList, specs: Sequence[ColumnSpec], viewer: ListViewer
) -> list[RegisterOwnListColumn]:
    """Checks the chosen columns.

    :param db: Database session.
    :param own: The list.
    :param specs: The columns in order.
    :param viewer: Who changes the list.
    :return: New rows in that order.
    :raises OwnListError: 422 for no or too many columns, one named twice, an unknown field, or an
        empty column without a heading.
    """
    if not specs:
        raise OwnListError(_("Bitte mindestens eine Spalte wählen."), 422, "columns")
    if len(specs) > MAX_COLUMNS:
        raise OwnListError(_("Höchstens %(max)d Spalten.") % {"max": MAX_COLUMNS}, 422, "columns")
    known = {
        field.id: field
        for field in custom_fields.list_fields(
            db, own.account_id, include_restricted=viewer.restricted
        )
    }
    seen: set[tuple[ListColumnKind, uuid.UUID | None]] = set()
    rows = []
    for place, spec in enumerate(specs):
        field_id, label = None, ""
        if spec.kind == ListColumnKind.FIELD:
            field = known.get(spec.field_id) if spec.field_id else None
            if field is None:
                raise OwnListError(
                    _("Dieses Feld gibt es nicht."), 422, f"columns.{place}.field_id"
                )
            field_id, label = field.id, field.name
        elif spec.kind == ListColumnKind.BLANK:
            wrong = f"columns.{place}.label"
            label = _text(spec.label, MAX_LABEL, _("Überschrift"), wrong)
            if not label:
                raise OwnListError(
                    _("Eine leere Spalte braucht eine Überschrift, zum Beispiel „Unterschrift“."),
                    422,
                    wrong,
                )
        if spec.kind != ListColumnKind.BLANK:
            if (spec.kind, field_id) in seen:
                raise OwnListError(
                    _("Die Spalte „{name}“ steht doppelt in der Liste.").format(
                        name=label or COLUMN_LABELS[spec.kind]
                    ),
                    422,
                    f"columns.{place}.kind",
                )
            seen.add((spec.kind, field_id))
        rows.append(
            RegisterOwnListColumn(
                account_id=own.account_id,
                position=place,
                kind=spec.kind,
                field_id=field_id,
                label=label,
            )
        )
    return rows


def _apply(
    db: Session, own: RegisterOwnList, changes: Mapping[str, Any], viewer: ListViewer
) -> None:
    """Writes changes into a list, new or stored.

    :param db: Database session; flushed.
    :param own: The list.
    :param changes: What to change, by the names of the columns; ``columns`` holds ``ColumnSpec``.
        A filter that is left out stays, also one whose value is gone.
    :param viewer: Who changes it.
    :raises OwnListError: As the parts raise it.
    """
    with db.no_autoflush:
        if "name" in changes:
            own.name = _name(db, own, changes["name"])
        if "description" in changes:
            own.description = _text(
                changes["description"], MAX_DESCRIPTION, _("Beschreibung"), "description"
            )
        if "query" in changes:
            own.query = _text(changes["query"], MAX_QUERY, _("Suche"), "query")
        for key in ("status", "area", "function", "instrument"):
            if f"{key}_id" in changes:
                _set_reference(db, own, key, changes[f"{key}_id"])
        if "field_id" in changes or "field_value" in changes:
            _set_field_filter(db, own, changes, viewer)
        if "incomplete" in changes:
            _set_incomplete(own, changes["incomplete"], viewer)
        for key in _FLAGS:
            if changes.get(key) is not None:
                setattr(own, key, bool(changes[key]))
        _set_ages(own, changes)
        _set_order(own, changes)
        if changes.get("columns") is not None:
            own.columns = _columns(db, own, changes["columns"], viewer)
    try:
        with db.begin_nested():
            db.add(own)
            db.flush()
    except IntegrityError as error:
        if _NAME_INDEX in str(error.orig):
            raise _name_taken() from error
        raise OwnListError(
            _("Die Auswahl hat sich gerade geändert. Bitte prüfe sie und speichere noch einmal."),
            409,
        ) from error


def create_list(
    db: Session, account_id: uuid.UUID, values: Mapping[str, Any], viewer: ListViewer
) -> RegisterOwnList:
    """Makes a list.

    :param db: Database session; flushed, not committed.
    :param account_id: The club.
    :param values: As in ``update_list``; ``name`` and ``columns`` are needed.
    :param viewer: Who makes it.
    :return: The list.
    :raises OwnListError: As in ``update_list``, and 409 when the club has ``MAX_LISTS`` lists.
    """
    count = db.scalar(
        select(func.count())
        .select_from(RegisterOwnList)
        .where(RegisterOwnList.account_id == account_id)
    )
    if (count or 0) >= MAX_LISTS:
        raise coded(
            OwnListError(_("Höchstens %(max)d eigene Listen.") % {"max": MAX_LISTS}, 409, "name"),
            "limit_reached",
        )
    own = RegisterOwnList(
        id=uuid.uuid4(),
        account_id=account_id,
        incomplete="",
        field_value="",
        sort="name",
    )
    _apply(db, own, {"name": "", "columns": (), **values}, viewer)
    return own


def update_list(
    db: Session, own: RegisterOwnList, changes: Mapping[str, Any], viewer: ListViewer
) -> RegisterOwnList:
    """Changes a list; what is left out stays.

    :param db: Database session; flushed, not committed.
    :param own: The list.
    :param changes: Any of ``name``, ``description``, ``query``, ``status_id``, ``area_id``,
        ``function_id``, ``instrument_id``, ``field_id``, ``field_value``, ``unguarded``,
        ``incomplete``, ``former``, ``age_from``, ``age_to``, ``birth_month``, ``sort``,
        ``group_by``, ``landscape`` and ``columns`` (all of them as ``ColumnSpec``, in order).
    :param viewer: Who changes it.
    :return: The list.
    :raises OwnListError: 403 for a filter by missing mandates without the fees right, 404 when
        somebody has just deleted the list, 409 for a taken name, 422 for bad input.
    """
    # Two saves at once would each replace the columns they read and leave both sets behind
    locked = db.scalar(
        select(RegisterOwnList)
        .where(RegisterOwnList.id == own.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if locked is None:
        raise OwnListError("", 404)
    _apply(db, own, changes, viewer)
    return own


def copy_list(db: Session, own: RegisterOwnList, viewer: ListViewer) -> RegisterOwnList:
    """Makes a copy of a list to change it into another one.

    :param db: Database session; flushed, not committed.
    :param own: The list.
    :param viewer: Who copies it.
    :return: The copy, "Kopie von …" with a number when that name is taken. Filters whose value is
        gone are copied with their note, columns whose field is gone are left out.
    :raises OwnListError: 409 when the club has ``MAX_LISTS`` lists, 422 when no column is left.
    """
    taken = {each.name.casefold() for each in all_lists(db, own.account_id)}
    base = _("Kopie von {name}").format(name=own.name)
    name = base[:MAX_NAME]
    number = 1
    while name.casefold() in taken:
        number += 1
        tail = f" ({number})"
        name = base[: MAX_NAME - len(tail)] + tail
    columns = [
        ColumnSpec(column.kind, column.field_id, column.label)
        for column in own.columns
        if column.kind != ListColumnKind.FIELD or column.field_id is not None
    ]
    copy = create_list(db, own.account_id, {"name": name, "columns": columns}, viewer)
    # The choice itself was checked when it was made, and a note of a value that is gone stays
    for key in (column.key for column in RegisterOwnList.__table__.columns):
        if key not in ("id", "account_id", "name", "created_at"):
            setattr(copy, key, getattr(own, key))
    db.flush()
    return copy


def delete_list(db: Session, own: RegisterOwnList) -> None:
    """Deletes a list; the people in it are not touched.

    :param db: Database session; flushed, not committed.
    :param own: The list.
    """
    db.delete(own)
    db.flush()
