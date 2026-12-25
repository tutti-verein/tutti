# SPDX-License-Identifier: AGPL-3.0-or-later
"""API of the inventory import (#204): check a workbook, then write it.

``POST …/inventory/import/analyze`` only reports, ``POST …/inventory/import/apply`` checks the
same way and writes everything without errors in one transaction: items, loans and maintenance
records (#212). Without a ``plan`` the roles
of the sheets and the columns are guessed from their names; the answer names the plan used, so a
client can show and correct it. The file is never stored. Both need ``inventar.schreiben``,
loans are only taken over with ``inventar.ausgeben``.
"""

import json
from datetime import date
from decimal import Decimal
from typing import Annotated, Any, Literal

from fastapi import APIRouter, File, Form, Request, UploadFile, status
from pydantic import Field

from tutti.api.errors import ApiError, refused_field
from tutti.api.models import ResponseModel
from tutti.db import DbSession
from tutti.i18n import _
from tutti.models import MaintenanceKind, MaintenanceStatus
from tutti.modules.inventar.access import ISSUE, ApiInventoryWriteAccess
from tutti.modules.inventar.excel_import.service import (
    ImportConflictError,
    InventoryReport,
    SheetPlan,
    analyze,
    apply_import,
    role_choices,
    suggest_columns,
    suggest_plan,
)
from tutti.modules.inventar.service import ensure_default_categories
from tutti.parts import short_number
from tutti.ratelimit import enforce
from tutti.table_import import MAX_PLAN_LENGTH, ImportFileError, Sheet, parse_workbook, read_upload

router = APIRouter(prefix="/api/v1/g/{slug}/inventory/import", tags=["inventar"])

PLAN_DESCRIPTION = (
    'JSON object, sheet name to `{"role": …, "columns": {header or column index: field}}`; '
    "sheets left out keep the guessed plan, a new role without `columns` guesses the columns "
    "for that role. Roles: " + ", ".join(f"`{key}`" for key, _ in role_choices())
)


class SheetOut(ResponseModel):
    """One sheet with the plan that was used."""

    name: str
    role: str = Field(description="`items`, `area:<key>`, `loans`, `maintenance` or `skip`")
    headers: list[str]
    columns: dict[str, str] = Field(description="Column index (as text) to field key")
    rows: int
    note: str | None = Field(description="Why the sheet is skipped")


class LoanPlanOut(ResponseModel):
    """A loan the import creates for an item."""

    recipient: str = Field(description="Name as stored, a member's display name when matched")
    member: bool = Field(description="Whether the name matched exactly one member")
    issued_on: date
    due_on: date | None
    returned_on: date | None = Field(description="`null` for an open loan")


class MaintenancePlanOut(ResponseModel):
    """A maintenance record the import creates for an item (#212)."""

    kind: MaintenanceKind = Field(description="`maintenance`, `repair` or `inspection`")
    status: MaintenanceStatus = Field(description="`open`, `in_progress`, `done` or `deferred`")
    description: str
    reported_on: date
    done_on: date | None
    provider: str | None
    cost: Decimal | None = Field(description="Euros with cents as text, e.g. `120.50`")
    next_due_on: date | None
    note: str | None


class ItemRowOut(ResponseModel):
    """What happens with one item, merged from all its rows."""

    number: str | None
    area: str | None
    name: str
    action: Literal["create", "update", "unchanged", "error"] = Field(
        description="`create`, `update`, `unchanged` or `error`"
    )
    sources: list[str] = Field(description="Sheet and row the item was built from")
    errors: list[str]
    warnings: list[str]
    changes: dict[str, list[str]] = Field(description="German field name to old and new value")
    retire: bool
    loans: list[LoanPlanOut]
    maintenance: list[MaintenancePlanOut]


class LoanRowOut(ResponseModel):
    """One row of the loan sheet."""

    source: str
    number: str
    recipient: str
    action: Literal["create", "skip", "error"] = Field(description="`create`, `skip` or `error`")
    messages: list[str]


class MaintenanceRowOut(ResponseModel):
    """One row of the sheet of maintenance and repairs (#212)."""

    source: str
    number: str
    description: str
    kind: MaintenanceKind | None = Field(description="Planned kind, `null` with errors")
    status: MaintenanceStatus | None = Field(description="Planned status, `null` with errors")
    action: Literal["create", "skip", "error"] = Field(description="`create`, `skip` or `error`")
    messages: list[str]


class NewCategoryOut(ResponseModel):
    """A category the import creates."""

    area: str
    name: str
    prefix: str


class NewValueOut(ResponseModel):
    """A size or other listed value the import adds to the list of a category (#485)."""

    area: str = Field(description="Key of the area")
    category: str = Field(description="Name of the category")
    field: str = Field(description="German label of the field, e.g. `Größe`")
    value: str


class ImportOutcomeOut(ResponseModel):
    """What a real run wrote."""

    created: int
    updated: int
    retired: int
    loans: int
    maintenance: int
    categories: int


class InventoryImportResult(ResponseModel):
    """Report of the check and, after ``apply``, what was written."""

    sheets: list[SheetOut]
    items: list[ItemRowOut]
    loans: list[LoanRowOut]
    maintenance: list[MaintenanceRowOut]
    new_categories: list[NewCategoryOut]
    new_locations: list[str] = Field(
        description="Locations added to the location list of the group (#490)"
    )
    new_manufacturers: list[str] = Field(
        description='Makers added to the lists of their areas, as "Instrumente: Yamaha" (#490)'
    )
    new_models: list[str] = Field(
        description='Models added to the lists of their makers, as "Instrumente · Yamaha: YTR"'
        " (#490)"
    )
    new_shops: list[str] = Field(description="Shops added to the shop list of the group (#490)")
    new_values: list[NewValueOut] = Field(
        description="Sizes and colours added to the lists of their categories (#485)"
    )
    importable: int = Field(description="Items, loans and maintenance records that `apply` writes")
    errors: int
    outcome: ImportOutcomeOut | None = Field(description="`null` for `analyze`")


def _plan(sheets: tuple[Sheet, ...], raw: str) -> list[SheetPlan]:
    """Builds the plan from the guess and the corrections of the client.

    :param sheets: Sheets of the file.
    :param raw: JSON text of the ``plan`` field, empty for the guess.
    :return: One plan per sheet.
    :raises ImportFileError: For a plan that is no JSON object or names unknown sheets.
    """
    plans = suggest_plan(sheets)
    if not raw.strip():
        return plans
    try:
        given: Any = json.loads(raw)
    except json.JSONDecodeError as error:
        raise ImportFileError(_("Der Plan ist kein JSON.")) from error
    if not isinstance(given, dict):
        raise ImportFileError(_("Der Plan muss ein JSON-Objekt sein."))
    names = [sheet.name for sheet in sheets]
    for name, entry in given.items():
        if name not in names:
            raise ImportFileError(_("Das Blatt „{name}“ gibt es nicht.").format(name=name))
        if not isinstance(entry, dict):
            raise ImportFileError(
                _("Der Plan für „{name}“ muss ein Objekt sein.").format(name=name)
            )
        index = names.index(name)
        sheet = sheets[index]
        role = entry.get("role", plans[index].role)
        if not isinstance(role, str) or role not in {key for key, _ in role_choices()}:
            raise ImportFileError(_("Unbekannte Rolle für „{name}“.").format(name=name))
        columns = plans[index].columns
        if role != plans[index].role:
            # A new role needs other fields: guess them again unless the client names them
            columns = suggest_columns(sheet.table.headers, role)
        if "columns" in entry:
            columns = {}
            if not isinstance(entry["columns"], dict):
                raise ImportFileError(
                    _("Die Spalten für „{name}“ müssen ein Objekt sein.").format(name=name)
                )
            for column, key in entry["columns"].items():
                position = short_number(column)
                if position is None or position >= len(sheet.table.headers):
                    if column not in sheet.table.headers:
                        raise ImportFileError(
                            _("Die Spalte „{column}“ gibt es in „{name}“ nicht.").format(
                                column=column, name=name
                            )
                        )
                    position = sheet.table.headers.index(column)
                if not isinstance(key, str):
                    raise ImportFileError(
                        _("Ungültiges Feld für die Spalte „{column}“.").format(column=column)
                    )
                columns[position] = key
        plans[index] = SheetPlan(sheet.name, role, columns)
    return plans


def _result(report: InventoryReport, outcome: ImportOutcomeOut | None) -> InventoryImportResult:
    """Converts a report for the answer.

    :param report: The report of ``analyze``.
    :param outcome: What was written, ``None`` for a check.
    :return: The answer.
    """
    return InventoryImportResult(
        sheets=[
            SheetOut(
                name=s.plan.name,
                role=s.plan.role,
                headers=list(s.headers),
                columns={str(i): key for i, key in sorted(s.plan.columns.items())},
                rows=s.rows,
                note=s.plan.note,
            )
            for s in report.sheets
        ],
        items=[
            ItemRowOut(
                number=item.number,
                area=item.area,
                name=item.name,
                action=item.action,
                sources=[str(source) for source in item.sources],
                errors=item.errors,
                warnings=item.warnings,
                changes={label: list(pair) for label, pair in item.changes.items()},
                retire=item.retire,
                loans=[
                    LoanPlanOut(
                        recipient=loan.recipient,
                        member=loan.membership_id is not None,
                        issued_on=loan.issued_on,
                        due_on=loan.due_on,
                        returned_on=loan.returned_on,
                    )
                    for loan in item.loans
                ],
                maintenance=[
                    MaintenancePlanOut(
                        kind=planned.kind.value,
                        status=planned.status.value,
                        description=planned.description,
                        reported_on=planned.reported_on,
                        done_on=planned.done_on,
                        provider=planned.provider,
                        cost=planned.cost.quantize(Decimal("0.01"))
                        if planned.cost is not None
                        else None,
                        next_due_on=planned.next_due_on,
                        note=planned.note,
                    )
                    for planned in item.maintenance
                ],
            )
            for item in report.items
        ],
        loans=[
            LoanRowOut(
                source=str(row.source),
                number=row.number,
                recipient=row.recipient,
                action=row.action,
                messages=row.messages,
            )
            for row in report.loans
        ],
        maintenance=[
            MaintenanceRowOut(
                source=str(row.source),
                number=row.number,
                description=row.description,
                kind=row.kind.value if row.kind else None,
                status=row.status.value if row.status else None,
                action=row.action,
                messages=row.messages,
            )
            for row in report.maintenance
        ],
        new_categories=[
            NewCategoryOut(area=c.area, name=c.name, prefix=c.prefix) for c in report.new_categories
        ],
        new_locations=report.new_locations,
        new_manufacturers=report.new_manufacturers,
        new_models=report.new_models,
        new_shops=report.new_shops,
        new_values=[
            NewValueOut(area=v.area, category=v.category, field=v.field, value=v.value)
            for v in report.new_values
        ],
        importable=report.importable,
        errors=report.errors,
        outcome=outcome,
    )


def _check(
    request: Request,
    ctx: ApiInventoryWriteAccess,
    db: DbSession,
    file: UploadFile,
    plan: str,
    create_categories: bool,
) -> InventoryReport:
    """Reads the file and checks it with the plan.

    :param request: Current request.
    :param ctx: Group context with ``inventar.schreiben``.
    :param db: Database session of the request.
    :param file: xlsx or CSV file.
    :param plan: JSON text of the corrections, empty for the guess.
    :param create_categories: Whether unknown categories are created.
    :return: The report.
    :raises HTTPException: 422 for unreadable files or plans, 429 when the user uploads too often.
    """
    enforce(request, "upload", str(ctx.user.id))
    try:
        sheets = parse_workbook(file.filename or "", read_upload(request, file))
    except ImportFileError as error:
        raise refused_field("file", str(error)) from error
    try:
        plans = _plan(sheets, plan)
    except ImportFileError as error:
        raise refused_field("plan", str(error)) from error
    if ensure_default_categories(db, ctx.group):
        db.commit()
    return analyze(
        db,
        ctx.group,
        sheets,
        plans,
        may_issue=ctx.can(ISSUE),
        create_categories=create_categories,
    )


@router.post("/analyze")
def analyze_import(
    request: Request,
    ctx: ApiInventoryWriteAccess,
    db: DbSession,
    file: Annotated[UploadFile, File()],
    plan: Annotated[str, Form(max_length=MAX_PLAN_LENGTH, description=PLAN_DESCRIPTION)] = "",
    create_categories: Annotated[bool, Form()] = True,
) -> InventoryImportResult:
    """Checks a workbook and reports what ``apply`` would do, without changing anything.

    :param request: Current request.
    :param ctx: Group context with ``inventar.schreiben``.
    :param db: Database session of the request.
    :param file: xlsx or CSV file.
    :param plan: Optional corrections of roles and columns as JSON.
    :param create_categories: Whether unknown categories would be created.
    :return: The report.
    :raises HTTPException: 422 for unreadable files or plans.
    """
    report = _check(request, ctx, db, file, plan, create_categories)
    return _result(report, None)


@router.post("/apply")
def apply_workbook(
    request: Request,
    ctx: ApiInventoryWriteAccess,
    db: DbSession,
    file: Annotated[UploadFile, File()],
    plan: Annotated[str, Form(max_length=MAX_PLAN_LENGTH, description=PLAN_DESCRIPTION)] = "",
    create_categories: Annotated[bool, Form()] = True,
) -> InventoryImportResult:
    """Checks a workbook and writes all items, loans and records without errors in one transaction.

    :param request: Current request.
    :param ctx: Group context with ``inventar.schreiben``.
    :param db: Database session of the request.
    :param file: xlsx or CSV file.
    :param plan: Optional corrections of roles and columns as JSON.
    :param create_categories: Whether unknown categories are created.
    :return: The report with what was written.
    :raises HTTPException: 422 for unreadable files or plans, 409 when the inventory changed
        while writing; nothing is written then.
    """
    report = _check(request, ctx, db, file, plan, create_categories)
    try:
        outcome = apply_import(db, ctx.group, report, ctx.user.id)
    except ImportConflictError as error:
        raise ApiError(
            status.HTTP_409_CONFLICT,
            "version_conflict",
            _("Inzwischen hat sich im Inventar etwas geändert. Bitte neu prüfen."),
        ) from error
    return _result(
        report,
        ImportOutcomeOut(
            created=outcome.created,
            updated=outcome.updated,
            retired=outcome.retired,
            loans=outcome.loans,
            maintenance=outcome.maintenance,
            categories=outcome.categories,
        ),
    )
