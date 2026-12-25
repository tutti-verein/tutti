# SPDX-License-Identifier: AGPL-3.0-or-later
"""Links of a project to other modules (#453): reserved material and the setlists it plays.

The only place writing ``planning_reservations`` and ``planning_references``. The module imports
neither the inventory nor the score archive: objects are found, named and checked through what
those modules announce in their ``ModuleSpec`` (``LoanKind.reservable``, ``LoanKind.describe``,
``LoanKind.search`` and ``LoanKind.stocks`` for reservations, ``reference_kinds`` for setlists).
Items are therefore only loaded the way the inventory loads them for its group (own items and
those shared with it). A kind whose module the group has off, or whose module the user may not
read, is not offered and its rows are not shown (``module_readable``); the rows stay stored.

- **Reservations** keep an object for a period of a project (decision of 05.12.2026: a real
  reservation). The organisation offers them to the core as ``RESERVATION_SOURCE``; the core
  refuses to issue a reserved object to anybody else in that period (``tutti.loans.reservations``).
  Only projects that are not finished or cancelled reserve. A stock (#483) reserves units. The
  project page shows whether an object is out, in repair or reserved twice then (``hints``).
  ``material_checklist`` turns the reservations into the checklist "Material" (#447).
- **References** name objects of another module the project uses, so far the setlists of the
  score archive, with links to the setlist and its folder ("Mappe").

Templates and copies (#448) take neither along: a reservation belongs to the dates of one event
(the next one may need other material, and a copy would block items silently), and the setlist of
the next concert is a new one. Moving a project (``plan_templates.shift_project``) moves its
reservations with it (``shift_reservations``). Writing needs ``organisation.schreiben``; objects of
another group raise ``LookupError``, input that breaks a rule ``PlanningError``.
"""

import uuid
from collections.abc import Collection
from dataclasses import dataclass, field
from datetime import date

from sqlalchemy import select
from sqlalchemy.orm import Session

from tutti.access import GroupContext
from tutti.change_seq import lock_groups
from tutti.clock import today
from tutti.date_limits import check_days
from tutti.display_text import shown_unit
from tutti.error_codes import coded
from tutti.i18n import N_, _, _l
from tutti.loans.kinds import (
    LoanKind,
    LoanObject,
    Reservation,
    ReservationSource,
    counted_label,
)
from tutti.loans.reservations import ObjectHint, hints
from tutti.models import (
    Group,
    PlanningChecklist,
    PlanningProject,
    PlanningReference,
    PlanningReservation,
)
from tutti.modules.organisation.access import WRITE
from tutti.modules.organisation.checklists import (
    ChecklistValues,
    ItemValues,
    create_checklist,
    create_item,
    items,
)
from tutti.modules.organisation.duplicates import refuse_duplicate
from tutti.modules.organisation.service import OPEN_STATUSES, PlanningError, add_days
from tutti.references.kinds import ReferenceKind, ReferenceTarget

# Most reservations and references of one project; a festival reserves a few dozen items
MAX_RESERVATIONS = 300
MAX_REFERENCES = 50
MAX_QUANTITY = 9999
# A reservation spans at most a year; longer is a typing mistake, not an event
MAX_DAYS = 366
MAX_NOTE = 500
# Name of the checklist made from the reservations (#447)
MATERIAL_CHECKLIST = "Material"
# Most search results the forms offer at once
SEARCH_LIMIT = 20
# Name of an object that is gone or no longer visible to the group
GONE = N_("Nicht mehr vorhanden")
# Refusal for an item another group shares with this one (#453)
SHARED_NOT_RESERVABLE = N_(
    "Vormerken lassen sich nur eigene Gegenstände, nicht die anderer Gruppen."
)


@dataclass(frozen=True)
class ReservationValues:
    """Values of a reservation as entered.

    :param kind: Loan kind of the object (``inventar.item``).
    :param object_id: The object.
    :param starts_on: First day; required.
    :param ends_on: Last day; required, not before the first.
    :param quantity: Units; 1 for a single object.
    :param note: Free text, e.g. "mit Seitenwänden".
    """

    kind: str
    object_id: uuid.UUID | None
    starts_on: date | None
    ends_on: date | None
    quantity: int = 1
    note: str | None = None


@dataclass
class ReservationRow:
    """A reservation as the project page and the API show it.

    :param reservation: The stored row.
    :param kind: Its loan kind.
    :param target: Name and page of the object, ``None`` when it is gone.
    :param hints: Why the object may be missing then (out, in repair, reserved twice).
    """

    reservation: PlanningReservation
    kind: LoanKind
    target: LoanObject | None
    hints: list[ObjectHint] = field(default_factory=list)

    @property
    def label(self) -> str:
        """Names the object.

        :return: Its label, ``GONE`` when it no longer exists.
        """
        return self.target.label if self.target is not None else _(GONE)

    @property
    def problem(self) -> bool:
        """Tells whether the object is surely missing in the period.

        :return: ``True`` when it is gone or a serious hint applies.
        """
        return self.target is None or any(hint.serious for hint in self.hints)


@dataclass(frozen=True)
class ReferenceRow:
    """A reference as the project page and the API show it.

    :param reference: The stored row.
    :param kind: Its kind.
    :param target: Name and pages of the object, ``None`` when it is gone.
    """

    reference: PlanningReference
    kind: ReferenceKind
    target: ReferenceTarget | None


# --- Loading --------------------------------------------------------------------------------


def reservation_in_group(
    db: Session, group: Group, reservation_id: uuid.UUID
) -> PlanningReservation:
    """Loads a reservation of the group.

    :param db: Database session.
    :param group: Group of the request.
    :param reservation_id: Id of the reservation.
    :return: The reservation.
    :raises LookupError: when it does not exist in this group.
    """
    row = db.get(PlanningReservation, reservation_id)
    if row is None or row.group_id != group.id:
        raise LookupError(reservation_id)
    return row


def reference_in_group(db: Session, group: Group, reference_id: uuid.UUID) -> PlanningReference:
    """Loads a reference of the group.

    :param db: Database session.
    :param group: Group of the request.
    :param reference_id: Id of the reference.
    :return: The reference.
    :raises LookupError: when it does not exist in this group.
    """
    row = db.get(PlanningReference, reference_id)
    if row is None or row.group_id != group.id:
        raise LookupError(reference_id)
    return row


def reservable_kinds(ctx: GroupContext) -> list[LoanKind]:
    """Lists the kinds the user can see reservations of: module on and readable.

    :param ctx: Group context of the request.
    :return: Kinds in registry order; empty when the inventory is off or not readable.
    """
    # Imported here: the registry imports this package while it builds its list of modules
    from tutti.modules import usable_modules

    return [kind for module in usable_modules(ctx) for kind in module.loan_kinds if kind.reservable]


def reference_kinds(ctx: GroupContext) -> list[ReferenceKind]:
    """Lists the kinds of references the user can see.

    :param ctx: Group context of the request.
    :return: Kinds in registry order; empty when the score archive is off or not readable.
    """
    from tutti.modules import usable_modules

    return [
        kind
        for module in usable_modules(ctx)
        for kind in module.reference_kinds
        if ctx.can(kind.permission)
    ]


def default_period(project: PlanningProject) -> tuple[date, date]:
    """Suggests the period of a new reservation: the event days, else the planning period.

    :param project: The project.
    :return: First and last day; today for a project without days.
    """
    start = project.event_starts_on or project.starts_on or today()
    end = project.event_ends_on or (project.ends_on if not project.event_starts_on else None)
    return start, max(end or start, start)


def reservation_rows(
    db: Session, ctx: GroupContext, project: PlanningProject
) -> list[ReservationRow]:
    """Lists the reservations of a project the user may see, with names and hints.

    :param db: Database session.
    :param ctx: Group context of the request.
    :param project: The project, loaded with ``project_in_group``.
    :return: Rows by first day and name; rows of kinds the user cannot see are left out.
    """
    kinds = {kind.key: kind for kind in reservable_kinds(ctx)}
    if not kinds:
        return []
    stored = db.scalars(
        select(PlanningReservation).where(
            PlanningReservation.project_id == project.id,
            PlanningReservation.kind.in_(list(kinds)),
        )
    ).all()
    rows: list[ReservationRow] = []
    for key, kind in kinds.items():
        mine = [row for row in stored if row.kind == key]
        if not mine:
            continue
        shown = kind.describe(db, ctx.group.id, {row.object_id for row in mine})
        found = hints(
            db, ctx, kind, [(row.id, row.object_id, row.starts_on, row.ends_on) for row in mine]
        )
        rows.extend(
            ReservationRow(row, kind, shown.get(row.object_id), found.get(row.id, []))
            for row in mine
        )
    rows.sort(key=lambda row: (row.reservation.starts_on, row.label.casefold()))
    return rows


def reference_rows(db: Session, ctx: GroupContext, project: PlanningProject) -> list[ReferenceRow]:
    """Lists the references of a project the user may see, with names and links.

    :param db: Database session.
    :param ctx: Group context of the request.
    :param project: The project, loaded with ``project_in_group``.
    :return: Rows by day of the object and name; kinds the user cannot see are left out.
    """
    kinds = {kind.key: kind for kind in reference_kinds(ctx)}
    if not kinds:
        return []
    stored = db.scalars(
        select(PlanningReference).where(
            PlanningReference.project_id == project.id,
            PlanningReference.kind.in_(list(kinds)),
        )
    ).all()
    rows: list[ReferenceRow] = []
    for key, kind in kinds.items():
        mine = [row for row in stored if row.kind == key]
        if mine:
            shown = kind.describe(db, ctx.group.id, {row.object_id for row in mine})
            rows.extend(ReferenceRow(row, kind, shown.get(row.object_id)) for row in mine)
    rows.sort(
        key=lambda row: (
            row.target is None,
            row.target.day or date.max if row.target else date.max,
            row.target.label.casefold() if row.target else "",
        )
    )
    return rows


# --- Reservations ---------------------------------------------------------------------------


def _kind_for(ctx: GroupContext, key: str) -> LoanKind:
    """Finds a reservable kind the user may see.

    :param ctx: Group context of the request.
    :param key: Loan kind.
    :return: The kind.
    :raises PlanningError: for a kind that cannot be reserved here.
    """
    from tutti.modules import reservable_kind

    kind = reservable_kind(ctx, key)
    if kind is None:
        raise PlanningError(_("Diese Art von Gegenstand lässt sich hier nicht vormerken."), "kind")
    return kind


def _checked(
    db: Session,
    ctx: GroupContext,
    kind: LoanKind,
    values: ReservationValues,
    row: PlanningReservation | None = None,
) -> tuple[uuid.UUID, date, date, int, str | None]:
    """Checks the values of a reservation.

    :param db: Database session.
    :param ctx: Group context of the request.
    :param kind: Loan kind of the object.
    :param values: Values as entered.
    :param row: The reservation being changed, ``None`` for a new one.
    :return: Object, first and last day, units and note.
    :raises PlanningError: for an object the group does not see or does not own (shared by another
        group), a missing or wrong period, too many days or a quantity that does not fit it.
    """
    if values.object_id is None:
        raise PlanningError(_("Bitte einen Gegenstand wählen."), "object_id")
    if values.object_id not in kind.describe(db, ctx.group.id, [values.object_id]):
        raise PlanningError(_("Diesen Gegenstand gibt es in der Gruppe nicht."), "object_id")
    if not _own(db, ctx, kind, values.object_id):
        raise PlanningError(_(SHARED_NOT_RESERVABLE), "object_id")
    if values.starts_on is None:
        raise PlanningError(_("Bitte den ersten Tag angeben."), "starts_on")
    if values.ends_on is None:
        raise PlanningError(_("Bitte den letzten Tag angeben."), "ends_on")
    check_days(PlanningError, row, starts_on=values.starts_on, ends_on=values.ends_on)
    if values.ends_on < values.starts_on:
        raise PlanningError(_("Der letzte Tag kann nicht vor dem ersten liegen."), "ends_on")
    if (values.ends_on - values.starts_on).days >= MAX_DAYS:
        raise PlanningError(_("Eine Vormerkung dauert höchstens ein Jahr."), "ends_on")
    if values.quantity < 1 or values.quantity > MAX_QUANTITY:
        raise PlanningError(
            _("Die Menge muss zwischen 1 und {max} liegen.").format(max=MAX_QUANTITY), "quantity"
        )
    stocks = kind.stocks(db, [values.object_id], False) if kind.stocks else {}
    stock = stocks.get(values.object_id)
    if stock is None and values.quantity != 1:
        raise PlanningError(
            _("Nur von Beständen lässt sich mehr als eine Einheit vormerken."), "quantity"
        )
    if stock is not None and values.quantity > stock.quantity:
        raise PlanningError(
            _("Der Bestand hat nur {quantity} {unit}.").format(
                quantity=stock.quantity, unit=shown_unit(stock.unit)
            ),
            "quantity",
        )
    note = (values.note or "").strip() or None
    if note is not None and len(note) > MAX_NOTE:
        raise PlanningError(
            _("Die Notiz hat höchstens {max} Zeichen.").format(max=MAX_NOTE), "note"
        )
    return values.object_id, values.starts_on, values.ends_on, values.quantity, note


def create_reservation(
    db: Session, ctx: GroupContext, project: PlanningProject, values: ReservationValues
) -> PlanningReservation:
    """Reserves an object for a period of a project.

    The object may be out or reserved already at that time; the page then shows a hint. Only
    issuing it to others is refused afterwards.

    :param db: Database session, the caller commits.
    :param ctx: Group context of the request, with ``organisation.schreiben``.
    :param project: The project, loaded with ``project_in_group``.
    :param values: Values as entered.
    :return: The new reservation, flushed.
    :raises PlanningError: when a value breaks a rule or the project has too many.
    """
    kind = _kind_for(ctx, values.kind)
    object_id, start, end, quantity, note = _checked(db, ctx, kind, values)
    # Before counting, so two planners at the same moment do not pass the limit
    lock_groups(db, [project.group_id])
    count = len(
        db.scalars(
            select(PlanningReservation.id).where(PlanningReservation.project_id == project.id)
        ).all()
    )
    if count >= MAX_RESERVATIONS:
        raise coded(
            PlanningError(
                _("Höchstens {max} Vormerkungen je Projekt.").format(max=MAX_RESERVATIONS)
            ),
            "limit_reached",
        )
    row = PlanningReservation(
        id=uuid.uuid4(),
        group_id=project.group_id,
        project_id=project.id,
        kind=kind.key,
        object_id=object_id,
        quantity=quantity,
        starts_on=start,
        ends_on=end,
        note=note,
    )
    db.add(row)
    db.flush()
    return row


def update_reservation(
    db: Session, ctx: GroupContext, row: PlanningReservation, values: ReservationValues
) -> PlanningReservation:
    """Changes period, units and note of a reservation; the object stays.

    :param db: Database session, the caller commits.
    :param ctx: Group context of the request, with ``organisation.schreiben``.
    :param row: The reservation, loaded with ``reservation_in_group``.
    :param values: New values; ``kind`` and ``object_id`` are taken from the row.
    :return: The reservation, flushed.
    :raises PlanningError: when a value breaks a rule or the kind can no longer be reserved.
    """
    kind = _kind_for(ctx, row.kind)
    _object, start, end, quantity, note = _checked(
        db,
        ctx,
        kind,
        ReservationValues(
            row.kind, row.object_id, values.starts_on, values.ends_on, values.quantity, values.note
        ),
        row,
    )
    row.starts_on, row.ends_on, row.quantity, row.note = start, end, quantity, note
    db.flush()
    return row


def delete_reservation(db: Session, row: PlanningReservation) -> None:
    """Cancels a reservation; the object is free again.

    :param db: Database session, the caller commits.
    :param row: The reservation, loaded with ``reservation_in_group``.
    """
    db.delete(row)
    db.flush()


def shift_reservations(db: Session, project: PlanningProject, days: int) -> None:
    """Moves the reservations of a project with its days (``plan_templates.shift_project``).

    :param db: Database session, the caller flushes.
    :param project: The project.
    :param days: Days to move by.
    :raises PlanningError: see ``add_days``.
    """
    for row in db.scalars(
        select(PlanningReservation).where(PlanningReservation.project_id == project.id)
    ):
        row.starts_on = add_days(row.starts_on, days)
        row.ends_on = add_days(row.ends_on, days)


def material_checklist(
    db: Session, ctx: GroupContext, project: PlanningProject
) -> tuple[PlanningChecklist, int]:
    """Makes the checklist "Material" from the reservations of a project (#447).

    One item per reserved object (``2 × T-001 Bierzeltgarnitur``), to tick off while packing.
    A project that has the list already gets only the items it lacks, so the button may be
    pressed again after reserving more.

    :param db: Database session, the caller commits.
    :param ctx: Group context of the request, with ``organisation.schreiben``.
    :param project: The project, loaded with ``project_in_group``.
    :return: The checklist and the number of items added.
    :raises PlanningError: without reservations the user can see.
    """
    rows = [row for row in reservation_rows(db, ctx, project) if row.target is not None]
    if not rows:
        raise coded(
            PlanningError(_("Das Projekt hat noch keine Vormerkungen aus dem Inventar.")),
            "conflict",
        )
    titles = list(dict.fromkeys(counted_label(row.reservation.quantity, row.label) for row in rows))
    checklist = db.scalar(
        select(PlanningChecklist).where(
            PlanningChecklist.project_id == project.id,
            PlanningChecklist.name == MATERIAL_CHECKLIST,
        )
    )
    if checklist is None:
        checklist = create_checklist(
            db,
            ctx.group,
            project,
            ChecklistValues(MATERIAL_CHECKLIST),
            [ItemValues(title) for title in titles],
        )
        return checklist, len(titles)
    present = {item.title for item in items(db, checklist)}
    added = [title for title in titles if title not in present]
    for title in added:
        create_item(db, ctx.group, checklist, ItemValues(title))
    return checklist, len(added)


def search_objects(
    db: Session, ctx: GroupContext, kind: LoanKind, text: str
) -> dict[uuid.UUID, LoanObject]:
    """Finds objects to reserve by a typed text.

    :param db: Database session.
    :param ctx: Group context of the request.
    :param kind: A reservable kind the user may see.
    :param text: Typed text; empty finds nothing.
    :return: Name and page by id, best first; only own objects, not those other groups share.
    """
    wanted = text.strip()
    if not wanted or kind.search is None:
        return {}
    found = kind.search(db, ctx.group.id, wanted, SEARCH_LIMIT)
    return {
        object_id: target for object_id, target in found.items() if _own(db, ctx, kind, object_id)
    }


def _own(db: Session, ctx: GroupContext, kind: LoanKind, object_id: uuid.UUID) -> bool:
    """Tells whether an object belongs to the group itself, not shared with it by another.

    Decision on #453: a project reserves only its own group's objects. An item another group
    shares may be issued by the partner, but not held back for the partner's plans, so no group
    blocks the items of another.

    :param db: Database session.
    :param ctx: Group context of the request.
    :param kind: Loan kind of the object.
    :param object_id: The object, one the group sees.
    :return: ``True`` for an own object or a kind whose objects are never shared.
    """
    if kind.owner_of is None:
        return True
    return kind.owner_of(db, object_id) == ctx.group.id


# --- The source the core asks ---------------------------------------------------------------


def find_reservations(
    db: Session,
    kind: str,
    object_ids: Collection[uuid.UUID],
    starts_on: date,
    ends_on: date | None,
) -> list[Reservation]:
    """Returns the reservations of open projects that touch a period, for the core.

    :param db: Database session.
    :param kind: Loan kind of the objects.
    :param object_ids: Ids of the objects.
    :param starts_on: First day of the period.
    :param ends_on: Last day, ``None`` for an open end.
    :return: Reservations of every group; projects that are finished or cancelled reserve
        nothing.
    """
    query = (
        select(PlanningReservation, PlanningProject.name)
        .join(PlanningProject, PlanningProject.id == PlanningReservation.project_id)
        .where(
            PlanningReservation.kind == kind,
            PlanningReservation.object_id.in_(list(object_ids)),
            PlanningReservation.ends_on >= starts_on,
            PlanningProject.status.in_(OPEN_STATUSES),
        )
    )
    if ends_on is not None:
        query = query.where(PlanningReservation.starts_on <= ends_on)
    return [
        Reservation(
            id=row.id,
            group_id=row.group_id,
            kind=row.kind,
            object_id=row.object_id,
            quantity=row.quantity,
            starts_on=row.starts_on,
            ends_on=row.ends_on,
            title=name,
            path=f"/organisation/projects/{row.project_id}",
            owner_id=row.project_id,
        )
        for row, name in db.execute(query)
    ]


def cancel_reservation(db: Session, group_id: uuid.UUID, reservation_id: uuid.UUID) -> bool:
    """Cancels a reservation of a group from the side of the object (the inventory).

    :param db: Database session, the caller commits.
    :param group_id: Group that made the reservation.
    :param reservation_id: Id of the reservation.
    :return: ``False`` when the group has no such reservation.
    """
    row = db.get(PlanningReservation, reservation_id)
    if row is None or row.group_id != group_id:
        return False
    delete_reservation(db, row)
    return True


RESERVATION_SOURCE = ReservationSource(
    label=_l("Projekt"),
    override_permission=WRITE,
    find=find_reservations,
    cancel=cancel_reservation,
)


# --- References -----------------------------------------------------------------------------


def _reference_kind(ctx: GroupContext, key: str) -> ReferenceKind:
    """Finds a kind of reference the user may see.

    :param ctx: Group context of the request.
    :param key: Kind.
    :return: The kind.
    :raises PlanningError: for a kind that cannot be linked here.
    """
    from tutti.modules import usable_reference_kind

    kind = usable_reference_kind(ctx, key)
    if kind is None:
        raise PlanningError(_("Das lässt sich hier nicht verknüpfen."), "kind")
    return kind


def add_reference(
    db: Session,
    ctx: GroupContext,
    project: PlanningProject,
    kind_key: str,
    object_id: uuid.UUID | None,
) -> PlanningReference:
    """Links an object of another module to a project, e.g. the setlist of its concert.

    :param db: Database session, the caller commits.
    :param ctx: Group context of the request, with ``organisation.schreiben``.
    :param project: The project, loaded with ``project_in_group``.
    :param kind_key: Kind of the object (``noten.setlist``).
    :param object_id: The object.
    :return: The new reference, flushed.
    :raises PlanningError: for an unknown kind or object, one linked already or too many.
    """
    kind = _reference_kind(ctx, kind_key)
    if object_id is None:
        raise PlanningError(_("Bitte eine {label} wählen.").format(label=kind.label), "object_id")
    if object_id not in kind.describe(db, ctx.group.id, [object_id]):
        raise PlanningError(
            _("Diese {label} gibt es in der Gruppe nicht.").format(label=kind.label), "object_id"
        )
    existing = db.scalars(
        select(PlanningReference.object_id).where(PlanningReference.project_id == project.id)
    ).all()
    taken = coded(
        PlanningError(
            _("Die {label} gehört schon zum Projekt.").format(label=kind.label), "object_id"
        ),
        "already_exists",
    )
    if object_id in existing:
        raise taken
    if len(existing) >= MAX_REFERENCES:
        raise coded(
            PlanningError(
                _("Höchstens {max} Verknüpfungen je Projekt.").format(max=MAX_REFERENCES)
            ),
            "limit_reached",
        )
    row = PlanningReference(
        id=uuid.uuid4(),
        group_id=project.group_id,
        project_id=project.id,
        kind=kind.key,
        object_id=object_id,
    )
    with refuse_duplicate(db, taken):
        db.add(row)
    return row


def delete_reference(db: Session, row: PlanningReference) -> None:
    """Removes a link; the object itself stays.

    :param db: Database session, the caller commits.
    :param row: The reference, loaded with ``reference_in_group``.
    """
    db.delete(row)
    db.flush()


def search_references(
    db: Session, ctx: GroupContext, kind: ReferenceKind, text: str
) -> dict[uuid.UUID, ReferenceTarget]:
    """Finds objects to link by a typed text; empty gives the most likely ones.

    :param db: Database session.
    :param ctx: Group context of the request.
    :param kind: A kind the user may see.
    :param text: Typed text.
    :return: Targets by id, best first.
    """
    return dict(kind.search(db, ctx.group.id, text.strip(), SEARCH_LIMIT))
