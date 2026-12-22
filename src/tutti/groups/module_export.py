# SPDX-License-Identifier: AGPL-3.0-or-later
"""Export of a single module of one group from its administration (#728).

The job is an ``AccountExport`` with ``group_id`` and ``module_key`` set, so it shares everything
with the account export: the background run (``account_export.run_export``), the folder below
``accounts/<account_id>/exports``, the retention (``EXPORT_RETENTION_DAYS``) and the cleanup of
expired files (``purge_expired``). The archive has the layout of the account export for that one
module and group: ``tables/<group>/<module>.xlsx``, ``tables/<group>/<module>/<table>.csv`` and the
files below ``files/<group>/``. The core part (key ``allgemein``) is exported like a module.

Rights: whoever holds the setup right of the module (``ModuleSpec.export_permission``, for the core
``gruppe.verwalten``) and its read right (``ModuleSpec.read_permission``) may start an export, see
the list and download. What a person may read decides
the content: ``ModuleSpec.export_rights`` names the restricted permissions the module cares about,
the job stores which of them the requester held (``AccountExport.granted``), and the archive is
built without the rest (``table_export.restrict`` for declared tables, columns and files,
``ModuleSpec.export_restrict`` for rows). The account export never restricts. The core part
restricts the history and the loans by the permission of each object kind, so an admin without the
right for confidential committee items gets no history of them.
"""

import uuid
import zipfile
from collections.abc import Callable
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from tutti.access import GroupContext
from tutti.config import Settings
from tutti.filestore import file_store
from tutti.groups.account_export import (
    ExportRunningError,
    export_directory_key,
    group_folders,
    purge_expired,
    write_tables_of_module,
)
from tutti.groups.core_tables import CORE_KEY, core_tables
from tutti.groups.table_export import ExportTable, ModuleTables, restrict
from tutti.i18n import _
from tutti.models import AccountExport, ExportState, Group, User
from tutti.models.base import utc_now
from tutti.modules import MODULES, ModuleSpec, module_enabled, module_of, module_readable
from tutti.permissions import GROUP_ADMIN


def export_permission(key: str) -> str | None:
    """Gives the permission that lets a member export one module.

    :param key: Module key, or ``allgemein`` for the core.
    :return: The permission, ``None`` for a key that cannot be exported on its own.
    """
    if key == CORE_KEY:
        return GROUP_ADMIN
    spec = module_of(key)
    return spec.export_permission if spec and spec.table_export else None


def exportable_modules() -> tuple[ModuleSpec, ...]:
    """Lists the modules that can be exported on their own.

    :return: Specs with a table export and an export permission, in registry order.
    """
    return tuple(module for module in MODULES if module.table_export and module.export_permission)


def core_export_rights() -> tuple[str, ...]:
    """Lists the restricted permissions of the core part: those of history and loan kinds.

    :return: Distinct permission keys, sorted.
    """
    rights = {kind.read_permission for module in MODULES for kind in module.history_kinds}
    rights |= {kind.permission for module in MODULES for kind in module.loan_kinds}
    return tuple(sorted(rights))


def export_rights(key: str) -> tuple[str, ...]:
    """Lists the restricted permissions the export of a module looks at.

    :param key: Module key, or ``allgemein`` for the core.
    :return: Permission keys; empty for a module without restricted data.
    """
    if key == CORE_KEY:
        return core_export_rights()
    spec = module_of(key)
    return spec.export_rights if spec else ()


def module_available(ctx: GroupContext, key: str) -> bool:
    """Tells whether the group has what is asked for: the core always, a module while it is on.

    :param ctx: Group context of the request.
    :param key: Module key, or ``allgemein`` for the core.
    :return: ``True`` when the key names an exportable part the group has switched on.
    """
    if key == CORE_KEY:
        return True
    return export_permission(key) is not None and module_enabled(ctx.group, key)


def granted_rights(ctx: GroupContext, key: str) -> list[str]:
    """Collects the restricted permissions of a module that the requester holds.

    :param ctx: Group context of the request.
    :param key: Module key, or ``allgemein`` for the core.
    :return: The held permission keys, stored with the job.
    """
    return [right for right in export_rights(key) if ctx.can(right)]


def _restrict_core(tables: ModuleTables, may: Callable[[str | None], bool]) -> ModuleTables:
    """Drops the history events and loans of kinds the reader may not see.

    :param tables: The core tables, not changed.
    :param may: Tells whether the reader holds a permission.
    :return: A copy without those rows.
    """
    history = {
        kind.key: kind.read_permission for module in MODULES for kind in module.history_kinds
    }
    loans = {kind.key: kind.permission for module in MODULES for kind in module.loan_kinds}
    allowed = {"history": history, "loans": loans}
    result = ModuleTables(files=list(tables.files))
    for table in tables.tables:
        wanted = allowed.get(table.name)
        rows = table.rows
        if wanted is not None:
            # Fail closed: a kind no module announces has no permission to check, so it is dropped
            rows = [row for row in rows if row["kind"] in wanted and may(wanted[row["kind"]])]
        result.tables.append(
            ExportTable(table.name, table.title, table.columns, rows, table.requires)
        )
    return result


def export_readable(ctx: GroupContext, export: AccountExport) -> bool:
    """Tells whether the requester holds every restricted right the export was built with.

    An archive built for someone with more rights holds data this reader may not see, so it is
    neither listed nor served to them. A right lost since the start counts as well.

    :param ctx: Group context of the request.
    :param export: The export record.
    :return: ``True`` when all rights in ``export.granted`` are held now.
    """
    return all(ctx.can(right) for right in (export.granted or []))


def list_module_exports(db: Session, ctx: GroupContext, key: str) -> list[AccountExport]:
    """Lists the exports of one module of a group that the requester may read, newest first.

    :param db: Database session.
    :param ctx: Group context of the request.
    :param key: Module key, or ``allgemein`` for the core.
    :return: The export records, without those built with rights the requester does not hold.
    """
    exports = db.scalars(
        select(AccountExport)
        .where(AccountExport.group_id == ctx.group.id, AccountExport.module_key == key)
        .order_by(AccountExport.created_at.desc(), AccountExport.id.desc())
    ).all()
    return [export for export in exports if export_readable(ctx, export)]


def module_export_in_group(
    db: Session, group: Group, key: str, export_id: uuid.UUID
) -> AccountExport | None:
    """Loads an export of one module of a group.

    :param db: Database session.
    :param group: The group the export must belong to.
    :param key: Module key from the path.
    :param export_id: Id of the export.
    :return: The export, ``None`` for another group or module, or an unknown id.
    """
    return db.scalar(
        select(AccountExport).where(
            AccountExport.id == export_id,
            AccountExport.group_id == group.id,
            AccountExport.module_key == key,
        )
    )


def module_export_running(db: Session, group: Group, key: str) -> bool:
    """Tells whether an export of one module of a group is queued or running, whoever started it.

    :param db: Database session.
    :param group: The group.
    :param key: Module key, or ``allgemein`` for the core.
    :return: ``True`` while such a job exists; nothing else about it is told.
    """
    return (
        db.scalar(
            select(AccountExport.id).where(
                AccountExport.group_id == group.id,
                AccountExport.module_key == key,
                AccountExport.state.in_([ExportState.QUEUED, ExportState.RUNNING]),
            )
        )
        is not None
    )


def create_module_export(
    db: Session, group: Group, key: str, user: User, granted: list[str]
) -> AccountExport:
    """Records a new export job of one module; the caller starts the work with ``run_export``.

    :param db: Database session, the caller commits.
    :param group: The group to export from.
    :param key: Module key, or ``allgemein`` for the core.
    :param user: Who asks.
    :param granted: Restricted permissions the requester holds (``granted_rights``).
    :return: The queued export.
    :raises ExportRunningError: when this module of this group already has a queued or running
        export.
    """
    if module_export_running(db, group, key):
        raise ExportRunningError(_("Für dieses Modul läuft schon ein Export."))
    export = AccountExport(
        account_id=group.account_id,
        requested_by=user.id,
        group_id=group.id,
        module_key=key,
        granted=granted,
    )
    db.add(export)
    db.flush()
    return export


def module_export_file(settings: Settings, export: AccountExport) -> str | None:
    """Returns the key of the file of a finished module export if it still exists.

    :param settings: Settings naming the file store.
    :param export: The export record.
    :return: Key of the ZIP, ``None`` when the export is not done, expired or removed.
    """
    if export.state != ExportState.DONE or not export.file_name:
        return None
    if export.expires_at is not None and export.expires_at <= utc_now():
        return None
    key = f"{export_directory_key(export.account_id)}/{export.file_name}"
    return key if file_store(settings).size(key) is not None else None


def module_export_denial(ctx: GroupContext, key: str) -> int | None:
    """Tells why the requester may not use the export of a module, shared by web and API.

    The switch of the module comes first (404, before the right is looked at), then the setup
    right of the module (403), then its read right: an export never holds more than the person
    may read.

    :param ctx: Group context of the request.
    :param key: Module key, or ``allgemein`` for the core.
    :return: ``404`` when the module is off or cannot be exported, ``403`` when a right is
        missing, ``None`` when the requester may go on.
    """
    if not module_available(ctx, key):
        return 404
    if not ctx.can(export_permission(key) or ""):
        return 403
    if key != CORE_KEY and not module_readable(ctx, key):
        return 403
    return None


def start_module_export(
    db: Session, settings: Settings, ctx: GroupContext, key: str
) -> AccountExport:
    """Cleans up expired files and records a new export of a module; the caller commits and starts.

    :param db: Database session, the caller commits.
    :param settings: Settings naming the file store.
    :param ctx: Group context of the request.
    :param key: Module key, or ``allgemein`` for the core.
    :return: The queued export; the caller runs ``run_export`` for it after the commit.
    :raises ExportRunningError: when this module of this group already has a running export.
    """
    purge_expired(db, settings)
    return create_module_export(db, ctx.group, key, ctx.user, granted_rights(ctx, key))


def readable_module_export_file(
    db: Session, settings: Settings, ctx: GroupContext, key: str, export_id: uuid.UUID
) -> str | None:
    """Finds the file of a finished export the requester may download.

    :param db: Database session.
    :param settings: Settings naming the file store.
    :param ctx: Group context of the request.
    :param key: Module key from the path.
    :param export_id: Export from the path.
    :return: Key of the ZIP; ``None`` for an export of another group or module, an unfinished or
        expired one, or one built with rights the requester does not hold.
    """
    export = module_export_in_group(db, ctx.group, key, export_id)
    if export is None or not export_readable(ctx, export):
        return None
    return module_export_file(settings, export)


def build_module_archive(
    db: Session, settings: Settings, export: AccountExport, target: Path
) -> None:
    """Builds the ZIP of a module export, without what the requester may not read.

    :param db: Database session.
    :param settings: Settings naming the file store.
    :param export: The job; ``group_id``, ``module_key`` and ``granted`` say what to build.
    :param target: File to write.
    :raises ValueError: when the group or module is gone or the module is switched off now.
    """
    group = db.get(Group, export.group_id) if export.group_id else None
    key = export.module_key or ""
    if group is None or export_permission(key) is None:
        raise ValueError("The group or the module of the export does not exist")
    granted = set(export.granted or [])

    def may(permission: str | None) -> bool:
        """Tells whether the requester held a restricted permission when they asked.

        :param permission: Permission key, ``None`` for no demand.
        :return: ``True`` without a demand or when it was held.
        """
        return permission is None or permission in granted

    if key == CORE_KEY:
        tables = _restrict_core(restrict(core_tables(db, group), may), may)
    else:
        spec = module_of(key)
        if spec is None or spec.table_export is None or not module_enabled(group, key):
            raise ValueError("The module is switched off")
        tables = restrict(spec.table_export(db, group), may)
        if spec.export_restrict is not None:
            tables = spec.export_restrict(tables, may)
    folder = group_folders([group])[group.id]
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as archive:
        write_tables_of_module(archive, file_store(settings), folder, key, tables)
