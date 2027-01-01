# SPDX-License-Identifier: AGPL-3.0-or-later
"""The part "allgemein" of the table export: what the core stores about a group (#728).

Tables ``group`` (settings and print design), ``members`` (memberships with the instruments they
play), ``roles``, ``member_roles``, ``history`` (the protocol of all objects), ``loans`` (every
loan of every module), ``loan_terms``, ``object_links`` (the codes of the printed QR labels),
``value_lists`` (makers, models, locations, shops, circles), ``role_audit``, ``slug_aliases``
(former slugs of the group) and ``addresses`` (the shared address book, #1435). Members appear by
display name only, never with the subject or e-mail address of the identity provider, and no secret
(share tokens, calendar tokens) is exported. Times are the local time of the instance. The modules
describe their own parts through ``ModuleSpec.table_export``; this one has no spec,
``build_archive`` calls ``core_tables`` directly under the key ``CORE_KEY``.
"""

import json
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from tutti.groups.table_export import (
    ColumnKind,
    ExportColumn,
    ExportFile,
    ExportTable,
    ModuleTables,
    TableSchema,
)
from tutti.models import (
    AccountingBooks,
    Address,
    Group,
    GroupRole,
    GroupSlugAlias,
    Loan,
    LoanTerms,
    MemberInstrument,
    Membership,
    ObjectEvent,
    ObjectLink,
    RoleAuditEntry,
    RoleSource,
    User,
    ValueList,
    membership_roles,
)

CORE_KEY = "allgemein"

_TEXT, _INT, _BOOL, _DATE, _DATETIME, _ID = (
    ColumnKind.TEXT,
    ColumnKind.INT,
    ColumnKind.BOOL,
    ColumnKind.DATE,
    ColumnKind.DATETIME,
    ColumnKind.ID,
)

GROUP_SCHEMA = TableSchema(
    "group",
    "Gruppe",
    (
        ExportColumn("id", "ID", _ID),
        ExportColumn("slug", "Kurzname", _TEXT),
        ExportColumn("name", "Name", _TEXT),
        ExportColumn("account_id", "Konto-ID", _ID),
        ExportColumn("account_name", "Konto", _TEXT),
        ExportColumn("accounting_books_id", "ID der weiteren Buchhaltung", _ID),
        ExportColumn("accounting_books_name", "Weitere Buchhaltung", _TEXT),
        ExportColumn("enabled_modules", "Eingeschaltete Module", _TEXT),
        ExportColumn("module_order", "Reihenfolge der Module", _TEXT),
        ExportColumn("print_primary_color", "Druckfarbe", _TEXT),
        ExportColumn("print_accent_color", "Akzentfarbe", _TEXT),
        ExportColumn("print_font", "Druckschrift", _TEXT),
        ExportColumn("print_heading_font_name", "Name der Überschriftschrift", _TEXT),
        ExportColumn("logo_original_name", "Dateiname des Logos", _TEXT),
        ExportColumn("logo_uploaded_at", "Logo hochgeladen am", _DATETIME),
        ExportColumn("logo_file", "Logo (Datei im Archiv)", _TEXT),
        ExportColumn("heading_font_file", "Überschriftschrift (Datei im Archiv)", _TEXT),
        ExportColumn("slip_signatures", "Unterschriften auf dem Leihschein", _BOOL),
        ExportColumn("slip_guardian_line", "Zeile für Erziehungsberechtigte", _BOOL),
        ExportColumn("created_at", "Angelegt am", _DATETIME),
    ),
)

MEMBERS_SCHEMA = TableSchema(
    "members",
    "Mitglieder",
    (
        ExportColumn("id", "ID der Mitgliedschaft", _ID),
        ExportColumn("user_id", "Benutzer-ID", _ID),
        ExportColumn("display_name", "Name", _TEXT),
        ExportColumn("instruments", "Instrumente", _TEXT),
        ExportColumn("roles", "Rollen", _TEXT),
        ExportColumn("last_seen_on", "Zuletzt gesehen", _DATE),
        ExportColumn("source", "Herkunft", _TEXT),
    ),
)

ROLES_SCHEMA = TableSchema(
    "roles",
    "Rollen",
    (
        ExportColumn("id", "ID", _ID),
        ExportColumn("key", "Schlüssel", _TEXT),
        ExportColumn("name", "Name", _TEXT),
        ExportColumn("permissions", "Rechte", _TEXT),
    ),
)

MEMBER_ROLES_SCHEMA = TableSchema(
    "member_roles",
    "Rollen der Mitglieder",
    (
        ExportColumn("id", "ID (Mitgliedschaft:Rolle)", _ID),
        ExportColumn("membership_id", "ID der Mitgliedschaft", _ID),
        ExportColumn("user_id", "Benutzer-ID", _ID),
        ExportColumn("display_name", "Name", _TEXT),
        ExportColumn("role_id", "Rollen-ID", _ID),
        ExportColumn("role_name", "Rolle", _TEXT),
        ExportColumn("source", "Herkunft", _TEXT),
    ),
)

HISTORY_SCHEMA = TableSchema(
    "history",
    "Protokoll",
    (
        ExportColumn("id", "ID", _ID),
        ExportColumn("seq", "Reihenfolge", _INT),
        ExportColumn("occurred_at", "Zeitpunkt", _DATETIME),
        ExportColumn("kind", "Art des Objekts", _TEXT),
        ExportColumn("object_id", "Objekt-ID", _ID),
        ExportColumn("event", "Ereignis", _TEXT),
        ExportColumn("user_id", "Benutzer-ID", _ID),
        ExportColumn("user_name", "Benutzer", _TEXT),
        ExportColumn("data", "Einzelheiten (JSON)", _TEXT),
        ExportColumn("note", "Notiz", _TEXT),
        ExportColumn("origin", "Herkunft", _TEXT),
    ),
)

LOANS_SCHEMA = TableSchema(
    "loans",
    "Ausleihen",
    (
        ExportColumn("id", "ID", _ID),
        ExportColumn("kind", "Art des Objekts", _TEXT),
        ExportColumn("object_id", "Objekt-ID", _ID),
        ExportColumn("object_label", "Objekt", _TEXT),
        ExportColumn("quantity", "Menge", _INT),
        ExportColumn("stock", "Aus einem Bestand", _BOOL),
        ExportColumn("written_off", "Als verloren ausgebucht", _BOOL),
        ExportColumn("recipient_kind", "Art des Empfängers", _TEXT),
        ExportColumn("recipient_membership_id", "ID der Mitgliedschaft des Empfängers", _ID),
        ExportColumn("recipient_user_id", "Benutzer-ID des Empfängers", _ID),
        ExportColumn("recipient_register_person_id", "ID der Person in der Mitgliederkartei", _ID),
        ExportColumn("recipient_name", "Empfänger", _TEXT),
        ExportColumn("recipient_contact", "Kontakt des Empfängers", _TEXT),
        ExportColumn("issued_on", "Ausgegeben am", _DATE),
        ExportColumn("issued_by_id", "Benutzer-ID des Ausgebenden", _ID),
        ExportColumn("issued_by_name", "Ausgegeben von", _TEXT),
        ExportColumn("due_on", "Fällig am", _DATE),
        ExportColumn("returned_on", "Zurückgegeben am", _DATE),
        ExportColumn("returned_by_id", "Benutzer-ID des Rücknehmenden", _ID),
        ExportColumn("returned_by_name", "Zurückgenommen von", _TEXT),
        ExportColumn("condition_out", "Zustand bei Ausgabe", _TEXT),
        ExportColumn("condition_in", "Zustand bei Rückgabe", _TEXT),
        ExportColumn("note", "Notiz", _TEXT),
        ExportColumn("confirmed_at", "Empfang bestätigt am", _DATETIME),
        ExportColumn("confirmed_terms", "Bestätigte Leihbedingungen", _TEXT),
        ExportColumn("created_at", "Angelegt am", _DATETIME),
    ),
)

LOAN_TERMS_SCHEMA = TableSchema(
    "loan_terms",
    "Leihbedingungen",
    (
        ExportColumn("id", "ID", _ID),
        ExportColumn("scope", "Bereich", _TEXT),
        ExportColumn("text", "Text", _TEXT),
        ExportColumn("updated_at", "Geändert am", _DATETIME),
        ExportColumn("updated_by_id", "Benutzer-ID der Änderung", _ID),
        ExportColumn("updated_by_name", "Geändert von", _TEXT),
    ),
)

OBJECT_LINKS_SCHEMA = TableSchema(
    "object_links",
    "Kurzlinks",
    (
        ExportColumn("id", "ID", _ID),
        ExportColumn("code", "Code", _TEXT),
        ExportColumn("kind", "Art des Objekts", _TEXT),
        ExportColumn("object_id", "Objekt-ID", _ID),
        ExportColumn("created_at", "Angelegt am", _DATETIME),
    ),
)

VALUE_LISTS_SCHEMA = TableSchema(
    "value_lists",
    "Wertelisten",
    (
        ExportColumn("id", "ID (Liste:Position)", _ID),
        ExportColumn("list_id", "ID der Liste", _ID),
        ExportColumn("kind", "Art der Liste", _TEXT),
        ExportColumn("scope", "Geltungsbereich", _TEXT),
        ExportColumn("position", "Position", _INT),
        ExportColumn("value", "Wert", _TEXT),
    ),
)

ROLE_AUDIT_SCHEMA = TableSchema(
    "role_audit",
    "Rollenprotokoll",
    (
        ExportColumn("id", "ID", _ID),
        ExportColumn("at", "Zeitpunkt", _DATETIME),
        ExportColumn("actor_id", "Benutzer-ID", _ID),
        ExportColumn("actor_name", "Benutzer", _TEXT),
        ExportColumn("action", "Aktion", _TEXT),
        ExportColumn("subject", "Betrifft", _TEXT),
        ExportColumn("detail", "Einzelheiten (Text)", _TEXT),
        ExportColumn("detail_data", "Einzelheiten (JSON)", _TEXT),
        ExportColumn("origin", "Herkunft", _TEXT),
    ),
)

SLUG_ALIASES_SCHEMA = TableSchema(
    "slug_aliases",
    "Frühere Kurznamen",
    (
        ExportColumn("id", "ID", _ID),
        ExportColumn("slug", "Früherer Kurzname", _TEXT),
        ExportColumn("created_at", "Angelegt am", _DATETIME),
    ),
)

ADDRESSES_SCHEMA = TableSchema(
    "addresses",
    "Adressbuch",
    (
        ExportColumn("id", "ID", _ID),
        ExportColumn("name", "Name", _TEXT),
        ExportColumn("contact_person", "Ansprechperson", _TEXT),
        ExportColumn("address", "Anschrift", _TEXT),
        ExportColumn("email", "E-Mail", _TEXT),
        ExportColumn("salutation", "Anrede", _TEXT),
        ExportColumn("note", "Notiz", _TEXT),
        ExportColumn("created_at", "Angelegt am", _DATETIME),
        ExportColumn("updated_at", "Geändert am", _DATETIME),
    ),
)

CORE_TABLE_SCHEMAS: tuple[TableSchema, ...] = (
    GROUP_SCHEMA,
    MEMBERS_SCHEMA,
    ROLES_SCHEMA,
    MEMBER_ROLES_SCHEMA,
    HISTORY_SCHEMA,
    LOANS_SCHEMA,
    LOAN_TERMS_SCHEMA,
    OBJECT_LINKS_SCHEMA,
    VALUE_LISTS_SCHEMA,
    ROLE_AUDIT_SCHEMA,
    SLUG_ALIASES_SCHEMA,
    ADDRESSES_SCHEMA,
)


def _suffix(name: str | None) -> str:
    """Returns the file extension of a stored name, with the dot.

    :param name: Stored file name or ``None``.
    :return: Extension in lower case, empty without one.
    """
    return ("." + name.rsplit(".", 1)[1].lower()) if name and "." in name else ""


def _group_table(db: Session, group: Group, files: list[ExportFile]) -> ExportTable:
    """Builds the table with the one row of the group's settings.

    :param db: Database session.
    :param group: The group.
    :param files: Receives the logo and heading font when the group has them. The cells hold the
        relative path; ``resolve_file_paths`` turns it into the path in the archive.
    :return: The table ``group``.
    """
    logo_file = font_file = ""
    # Keys as ``groups.routes.group_asset_key`` builds them, not imported to keep the core light
    if group.logo_path:
        logo_file = f"{CORE_KEY}/logo{_suffix(group.logo_path)}"
        files.append(ExportFile(f"{group.id}/{group.logo_path}", logo_file, "group", "logo_file"))
    if group.print_heading_font_path:
        font_file = f"{CORE_KEY}/heading-font{_suffix(group.print_heading_font_path)}"
        files.append(
            ExportFile(
                f"{group.id}/{group.print_heading_font_path}",
                font_file,
                "group",
                "heading_font_file",
            )
        )
    # Only a group that does not share the main books of its account names any (#1389)
    books_id = group.accounting_books_id
    books = db.get(AccountingBooks, books_id) if books_id is not None else None
    row = {
        "id": group.id,
        "slug": group.slug,
        "name": group.name,
        "account_id": group.account_id,
        "account_name": group.account.name,
        "accounting_books_id": group.accounting_books_id,
        "accounting_books_name": books.name if books is not None else None,
        "enabled_modules": ", ".join(group.enabled_modules),
        "module_order": ", ".join(group.module_order or []),
        "print_primary_color": group.print_primary_color,
        "print_accent_color": group.print_accent_color,
        "print_font": group.print_font,
        "print_heading_font_name": group.print_heading_font_name,
        "logo_original_name": group.logo_original_name,
        "logo_uploaded_at": group.logo_uploaded_at,
        "logo_file": logo_file,
        "heading_font_file": font_file,
        "slip_signatures": group.slip_signatures,
        "slip_guardian_line": group.slip_guardian_line,
        "created_at": group.created_at,
    }
    return ExportTable.from_schema(GROUP_SCHEMA, [row])


def _history_rows(db: Session, group: Group) -> list[dict[str, Any]]:
    """Reads the protocol of all objects of the group, oldest first.

    :param db: Database session.
    :param group: The group.
    :return: One row per event.
    """
    # Columns instead of ORM objects: the history is the largest table and is read once
    events = db.execute(
        select(
            ObjectEvent.id,
            ObjectEvent.seq,
            ObjectEvent.occurred_at,
            ObjectEvent.kind,
            ObjectEvent.object_id,
            ObjectEvent.event,
            ObjectEvent.actor_id,
            ObjectEvent.actor_name,
            ObjectEvent.data,
            ObjectEvent.note,
            ObjectEvent.origin,
        )
        .where(ObjectEvent.group_id == group.id)
        .order_by(ObjectEvent.occurred_at, ObjectEvent.seq)
        .execution_options(yield_per=1000)
    )
    return [
        {
            "id": event.id,
            "seq": event.seq,
            "occurred_at": event.occurred_at,
            "kind": event.kind,
            "object_id": event.object_id,
            "event": event.event,
            "user_id": event.actor_id,
            "user_name": event.actor_name,
            "data": as_json(event.data),
            "note": event.note,
            "origin": event.origin,
        }
        for event in events
    ]


def as_json(value: Any) -> str:
    """Writes structured data as one line of JSON for a cell.

    :param value: JSON-compatible data or ``None``.
    :return: The JSON text, empty for ``None`` or an empty value.
    """
    return json.dumps(value, ensure_ascii=False, sort_keys=True, default=str) if value else ""


def _object_labels(db: Session, group: Group, loans: list[Loan]) -> dict[tuple[str, Any], str]:
    """Names the objects of the loans through the loan kinds of all modules.

    All modules count, also switched-off ones, because their loans stay in the export. Objects the
    module no longer finds (deleted) have no entry.

    :param db: Database session.
    :param group: The group.
    :param loans: The loans to name.
    :return: Label by kind and object id.
    """
    from tutti.modules import MODULES  # lazy: the registry imports the export types

    kinds = {kind.key: kind for module in MODULES for kind in module.loan_kinds}
    labels: dict[tuple[str, Any], str] = {}
    for key, kind in kinds.items():
        ids = {loan.object_id for loan in loans if loan.kind == key}
        if ids:
            for object_id, target in kind.describe(db, group.id, ids).items():
                labels[(key, object_id)] = target.label
    return labels


def _loan_rows(db: Session, group: Group, memberships: list[Membership]) -> list[dict[str, Any]]:
    """Reads every loan of the group, oldest first.

    :param db: Database session.
    :param group: The group.
    :param memberships: Memberships of the group, to resolve recipients to users.
    :return: One row per loan.
    """
    loans = list(
        db.scalars(
            select(Loan).where(Loan.group_id == group.id).order_by(Loan.issued_on, Loan.created_at)
        )
    )
    user_ids = {u for loan in loans for u in (loan.issued_by_id, loan.returned_by_id) if u}
    names = (
        dict(db.execute(select(User.id, User.display_name).where(User.id.in_(user_ids))).all())
        if user_ids
        else {}
    )
    member_user = {m.id: m.user_id for m in memberships}
    labels = _object_labels(db, group, loans)
    return [
        {
            "id": loan.id,
            "kind": loan.kind,
            "object_id": loan.object_id,
            "object_label": labels.get((loan.kind, loan.object_id), ""),
            "quantity": loan.quantity,
            "stock": loan.stock,
            "written_off": loan.written_off,
            "recipient_kind": loan.recipient_kind.value,
            "recipient_membership_id": loan.recipient_membership_id,
            "recipient_user_id": member_user.get(loan.recipient_membership_id),
            "recipient_register_person_id": loan.recipient_register_person_id,
            "recipient_name": loan.recipient_name,
            "recipient_contact": loan.recipient_contact,
            "issued_on": loan.issued_on,
            "issued_by_id": loan.issued_by_id,
            "issued_by_name": names.get(loan.issued_by_id, ""),
            "due_on": loan.due_on,
            "returned_on": loan.returned_on,
            "returned_by_id": loan.returned_by_id,
            "returned_by_name": names.get(loan.returned_by_id, ""),
            "condition_out": loan.condition_out.value if loan.condition_out else "",
            "condition_in": loan.condition_in.value if loan.condition_in else "",
            "note": loan.note,
            "confirmed_at": loan.confirmed_at,
            "confirmed_terms": loan.confirmed_terms,
            "created_at": loan.created_at,
        }
        for loan in loans
    ]


def _small_tables(db: Session, group: Group) -> list[ExportTable]:
    """Builds loan terms, short links, value lists, role protocol, former slugs and address book.

    :param db: Database session.
    :param group: The group.
    :return: The six tables in the order of ``CORE_TABLE_SCHEMAS``.
    """
    terms = db.scalars(
        select(LoanTerms).where(LoanTerms.group_id == group.id).order_by(LoanTerms.scope)
    )
    links = db.scalars(
        select(ObjectLink).where(ObjectLink.group_id == group.id).order_by(ObjectLink.created_at)
    )
    lists = db.scalars(
        select(ValueList)
        .where(ValueList.group_id == group.id)
        .order_by(ValueList.kind, ValueList.scope)
    )
    audit = db.scalars(
        select(RoleAuditEntry)
        .where(RoleAuditEntry.group_id == group.id)
        .order_by(RoleAuditEntry.at)
    )
    aliases = db.scalars(
        select(GroupSlugAlias)
        .where(GroupSlugAlias.group_id == group.id)
        .order_by(GroupSlugAlias.created_at, GroupSlugAlias.slug)
    )
    book = db.scalars(
        select(Address).where(Address.group_id == group.id).order_by(Address.name, Address.id)
    )
    return [
        ExportTable.from_schema(
            LOAN_TERMS_SCHEMA,
            [
                {
                    "id": t.id,
                    "scope": t.scope,
                    "text": t.text,
                    "updated_at": t.updated_at,
                    "updated_by_id": t.updated_by_id,
                    "updated_by_name": t.updated_by_name,
                }
                for t in terms
            ],
        ),
        ExportTable.from_schema(
            OBJECT_LINKS_SCHEMA,
            [
                {
                    "id": link.id,
                    "code": link.code,
                    "kind": link.kind,
                    "object_id": link.object_id,
                    "created_at": link.created_at,
                }
                for link in links
            ],
        ),
        ExportTable.from_schema(
            VALUE_LISTS_SCHEMA,
            [
                {
                    "id": f"{row.id}:{position}",
                    "list_id": row.id,
                    "kind": row.kind,
                    "scope": row.scope,
                    "position": position,
                    "value": value,
                }
                for row in lists
                for position, value in enumerate(row.values or [], start=1)
            ],
        ),
        ExportTable.from_schema(
            ROLE_AUDIT_SCHEMA,
            [
                {
                    "id": entry.id,
                    "at": entry.at,
                    "actor_id": entry.actor_id,
                    "actor_name": entry.actor_name,
                    "action": entry.action,
                    "subject": entry.subject,
                    "detail": entry.detail,
                    "detail_data": as_json(entry.detail_data),
                    "origin": entry.origin,
                }
                for entry in audit
            ],
        ),
        ExportTable.from_schema(
            SLUG_ALIASES_SCHEMA,
            [{"id": a.id, "slug": a.slug, "created_at": a.created_at} for a in aliases],
        ),
        ExportTable.from_schema(
            ADDRESSES_SCHEMA,
            [{each.key: getattr(a, each.key) for each in ADDRESSES_SCHEMA.columns} for a in book],
        ),
    ]


def core_tables(db: Session, group: Group) -> ModuleTables:
    """Describes everything the core stores about a group as tables.

    :param db: Database session.
    :param group: The group to export.
    :return: Tables of ``CORE_TABLE_SCHEMAS`` and the logo and heading font as files.
    """
    files: list[ExportFile] = []
    memberships = db.scalars(
        select(Membership)
        .where(Membership.group_id == group.id)
        .options(
            selectinload(Membership.user),
            selectinload(Membership.roles),
            selectinload(Membership.instruments).selectinload(MemberInstrument.instrument),
        )
    ).all()
    memberships = sorted(memberships, key=lambda m: (m.user.display_name.lower(), str(m.id)))
    members = [
        {
            "id": m.id,
            "user_id": m.user_id,
            "display_name": m.user.display_name,
            "instruments": "; ".join(sorted(i.label for i in m.instruments)),
            "roles": ", ".join(sorted(r.name for r in m.roles)),
            "last_seen_on": m.last_seen_on,
            "source": m.source.value,
        }
        for m in memberships
    ]
    roles = db.scalars(
        select(GroupRole).where(GroupRole.group_id == group.id).order_by(GroupRole.name)
    ).all()
    role_rows = [
        {
            "id": r.id,
            "key": r.key,
            "name": r.name,
            "permissions": ", ".join(sorted(r.permission_keys)),
        }
        for r in roles
    ]
    role_sources = {
        (membership_id, role_id): RoleSource(source)
        for membership_id, role_id, source in db.execute(
            select(
                membership_roles.c.membership_id,
                membership_roles.c.role_id,
                membership_roles.c.source,
            )
            .join(Membership, Membership.id == membership_roles.c.membership_id)
            .where(Membership.group_id == group.id)
        )
    }
    member_role_rows = [
        {
            "id": f"{m.id}:{r.id}",
            "membership_id": m.id,
            "user_id": m.user_id,
            "display_name": m.user.display_name,
            "role_id": r.id,
            "role_name": r.name,
            "source": role_sources.get((m.id, r.id), RoleSource.MANUAL).value,
        }
        for m in memberships
        for r in sorted(m.roles, key=lambda r: r.name)
    ]
    tables = [
        _group_table(db, group, files),
        ExportTable.from_schema(MEMBERS_SCHEMA, members),
        ExportTable.from_schema(ROLES_SCHEMA, role_rows),
        ExportTable.from_schema(MEMBER_ROLES_SCHEMA, member_role_rows),
        ExportTable.from_schema(HISTORY_SCHEMA, _history_rows(db, group)),
        ExportTable.from_schema(LOANS_SCHEMA, _loan_rows(db, group, list(memberships))),
        *_small_tables(db, group),
    ]
    return ModuleTables(tables, files)
