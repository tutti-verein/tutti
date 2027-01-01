# SPDX-License-Identifier: AGPL-3.0-or-later
"""What the core itself adds to the change log of a group: settings, address book, roles (#1458).

The changes of the modules come from ``ModuleSpec.history_kinds``. The core has no spec, so it lists
its kinds here like a module with the key ``gruppe``. The log of the roles stays the table it always
was (``role_audit_log``); ``role_events`` reads it in the form of events, without a second copy.
"""

import uuid
from collections.abc import Collection, Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Protocol

from sqlalchemy import BigInteger, Select, String, cast, func, literal, null, select
from sqlalchemy.orm import Session

from tutti.groups.role_admin import ACTION_LABELS, log_detail
from tutti.history.found import FoundObject, FoundObjects, short_name
from tutti.history.kinds import HistoryKind
from tutti.history.recorded import Recorded, recorded_kind
from tutti.i18n import _, _l
from tutti.models import Address, Group, LoanTerms, RoleAuditEntry, ValueList
from tutti.permissions import GROUP_ADMIN, ROLES_ADMIN
from tutti.value_lists import KINDS as VALUE_KINDS

if TYPE_CHECKING:
    from tutti.access import GroupContext

CORE_KEY = "gruppe"
SETTINGS_KIND = "gruppe.settings"
ADDRESS_KIND = "gruppe.address"
ROLE_KIND = "gruppe.role"


class LogSource(Protocol):
    """What the change log shows as a module: a ``ModuleSpec`` or the core."""

    @property
    def key(self) -> str:
        """Gives the stored key."""

    @property
    def label(self) -> object:
        """Gives the name."""


@dataclass(frozen=True)
class CoreSource:
    """The core as a source of the change log.

    :param key: Its key in the filters.
    :param label: Its name.
    """

    key: str
    label: object


CORE_SOURCE = CoreSource(CORE_KEY, _l("Gruppe"))


def _scope_labels() -> dict[str, object]:
    """Names the scopes of the loan terms.

    :return: Label by key.
    """
    from tutti.modules import all_terms_scopes

    return {key: scope.label for key, scope in all_terms_scopes().items()}


def _module_labels() -> dict[str, object]:
    """Names the modules.

    :return: Label by key.
    """
    from tutti.modules import MODULES

    return {module.key: module.label for module in MODULES}


GROUP_TABLE = Recorded(
    Group,
    SETTINGS_KIND,
    "group",
    _l("Einstellungen"),
    {
        "name": _l("Name"),
        "slug": _l("Kurzname"),
        "logo_path": _l("Logo"),
        "print_primary_color": _l("Hauptfarbe"),
        "print_accent_color": _l("Akzentfarbe"),
        "print_font": _l("Schrift"),
        "print_heading_font_path": _l("Schrift der Überschriften"),
        "enabled_modules": _l("Module"),
        "module_order": _l("Reihenfolge der Module"),
        "slip_signatures": _l("Unterschriftszeilen auf Leihscheinen"),
        "slip_guardian_line": _l("Zeile für Erziehungsberechtigte auf Leihscheinen"),
    },
    path="/admin/settings",
    quiet=frozenset({"logo_path", "print_heading_font_path", "module_order"}),
    labels={"enabled_modules": _module_labels},
    only_updates=True,
)
VALUE_LIST_TABLE = Recorded(
    ValueList,
    SETTINGS_KIND,
    "value_list",
    _l("Werteliste"),
    {"values": _l("Einträge")},
    name="kind",
    names=lambda: {key: kind.plural for key, kind in VALUE_KINDS.items()},
    only_updates=True,
)
# Written by statements of their own (``loans.terms``), so ``set_terms`` records the events
TERMS_TABLE = Recorded(
    LoanTerms,
    SETTINGS_KIND,
    "loan_terms",
    _l("Leihbedingungen"),
    {"text": _l("Text")},
    name="scope",
    names=_scope_labels,
    path="/admin/loan-terms",
    only_updates=True,
)
ADDRESS_TABLE = Recorded(
    Address,
    ADDRESS_KIND,
    "address",
    _l("Eintrag im Adressbuch"),
    {
        "name": _l("Name"),
        "contact_person": _l("Ansprechperson"),
        "address": _l("Anschrift"),
        "email": _l("E-Mail"),
        "salutation": _l("Anrede"),
        "note": _l("Notiz"),
    },
    name="name",
    path="/addresses",
    personal=True,
)
CORE_TABLES = (GROUP_TABLE, VALUE_LIST_TABLE, TERMS_TABLE, ADDRESS_TABLE)


def _named_permissions(detail: Any) -> Any:
    """Puts the names of the permissions in the place of their keys, which only the API needs.

    :param detail: ``detail_data`` of an entry of the role log.
    :return: The same values with names, a key that no longer exists stays as it is.
    """
    from tutti.modules import all_permissions

    if not isinstance(detail, Mapping):
        return detail
    names = {permission.key: str(permission.label) for permission in all_permissions()}
    return {
        name: [names.get(str(key), str(key)) for key in value]
        if name in ("permissions", "added", "removed") and isinstance(value, list)
        else value
        for name, value in detail.items()
    }


def _role_data(event: str, data: Mapping[str, Any]) -> dict[str, Any]:
    """Words the details of an entry of the role log in the language of the request.

    :param event: Its action.
    :param data: ``detail`` and ``detail_data`` as ``role_events`` hands them over.
    :return: The text as ``detail``, nothing without one.
    """
    entry = RoleAuditEntry(
        action=event,
        detail=data.get("detail"),
        detail_data=_named_permissions(data.get("detail_data")),
    )
    text = log_detail(entry)
    return {"detail": text} if text else {}


def _role_lines(event: str, data: Mapping[str, Any]) -> list[tuple[str, str]]:
    """Shows the details of an entry of the role log on the page.

    :param event: Its action.
    :param data: Details from ``_role_data``.
    :return: One line, none without details.
    """
    return [(_("Einzelheiten"), str(data["detail"]))] if data.get("detail") else []


def _find_role_entries(
    db: Session, ctx: "GroupContext", kind: HistoryKind, ids: Collection[uuid.UUID]
) -> FoundObjects:
    """Names the role or member an entry of the role log is about.

    The log knows them by name only, so each entry stands for itself and leads to the roles.

    :param db: Database session.
    :param ctx: Group context.
    :param kind: The kind.
    :param ids: Ids of the entries.
    :return: The entries by id.
    """
    rows = db.execute(
        select(RoleAuditEntry.id, RoleAuditEntry.action, RoleAuditEntry.subject).where(
            RoleAuditEntry.group_id == ctx.group.id, RoleAuditEntry.id.in_(ids)
        )
    ).tuples()
    return {
        entry_id: FoundObject(
            short_name(subject), "/admin/roles" if action.startswith("role.") else "/admin/members"
        )
        for entry_id, action, subject in rows
    }


SETTINGS_HISTORY_KIND = recorded_kind(
    SETTINGS_KIND,
    _l("Einstellungen"),
    GROUP_ADMIN,
    (GROUP_TABLE, VALUE_LIST_TABLE, TERMS_TABLE),
)
# Read with the right of a module that uses the address book (``may_read_addresses``), so the export
# asks for that besides this one
ADDRESS_HISTORY_KIND = recorded_kind(ADDRESS_KIND, _l("Adressbuch"), GROUP_ADMIN, (ADDRESS_TABLE,))
ROLE_HISTORY_KIND = HistoryKind(
    ROLE_KIND,
    _l("Rollen und Mitglieder"),
    read_permission=ROLES_ADMIN,
    write_permission=ROLES_ADMIN,
    events=ACTION_LABELS,
    core_events=(),
    present=_role_data,
    event_text=_role_lines,
    find_objects=_find_role_entries,
)


# Kinds with rows in the history; the role log is a table of its own
CORE_KINDS = (SETTINGS_HISTORY_KIND, ADDRESS_HISTORY_KIND)


def core_kinds(ctx: "GroupContext") -> list[HistoryKind]:
    """Lists the kinds of the core whose changes the reader may see.

    :param ctx: Group context of the request.
    :return: The kinds.
    """
    from tutti.modules import may_read_addresses

    kinds = []
    if ctx.can(GROUP_ADMIN):
        kinds.append(SETTINGS_HISTORY_KIND)
    if may_read_addresses(ctx):
        kinds.append(ADDRESS_HISTORY_KIND)
    if ctx.can(ROLES_ADMIN):
        kinds.append(ROLE_HISTORY_KIND)
    return kinds


def role_events(group_id: uuid.UUID) -> Select:
    """Reads the role log of a group in the form of ``ObjectEvent``.

    :param group_id: The group.
    :return: A query with the columns of ``ObjectEvent`` by name.
    """
    entry = RoleAuditEntry
    return select(
        entry.id.label("id"),
        literal(0, BigInteger).label("seq"),
        entry.group_id.label("group_id"),
        cast(literal(ROLE_KIND), String(64)).label("kind"),
        entry.id.label("object_id"),
        entry.action.label("event"),
        entry.at.label("occurred_at"),
        entry.actor_id.label("actor_id"),
        entry.actor_name.label("actor_name"),
        entry.origin.label("origin"),
        func.jsonb_build_object("detail", entry.detail, "detail_data", entry.detail_data).label(
            "data"
        ),
        cast(null(), String).label("note"),
    ).where(entry.group_id == group_id)
