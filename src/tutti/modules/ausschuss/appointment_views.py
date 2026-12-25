# SPDX-License-Identifier: AGPL-3.0-or-later
"""Data for the pages "Termine" and "Geburtstage" and for the building blocks (#596).

``appointment_routes`` keeps the routes and forms, this file collects what the templates show.
Appointments and birthdays reach the templates as plain rows, whether they come from the live
tables (the page "Termine", an open meeting) or from the snapshot of a closed meeting: the
snapshot holds JSON, so ``appointment_row_from_entry`` reads days and times back. A closed
meeting shows what it showed when it was closed and offers no buttons (``BlockView.editable``).
"""

import uuid
from dataclasses import dataclass, field
from datetime import date, time
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from tutti.access import GroupContext
from tutti.i18n import _, _l
from tutti.models import (
    AppointmentOrigin,
    AppointmentStatus,
    CommitteeAppointment,
    CommitteeBirthday,
    CommitteeMeeting,
    PlanningProject,
    Serenade,
)
from tutti.modules.ausschuss.access import WRITE
from tutti.modules.ausschuss.appointments import (
    STATUS_LABELS,
    AppointmentHint,
    block_appointments,
    can_see_projects,
    overlap_hints,
    project_names,
)
from tutti.modules.ausschuss.birthdays import MEMBER_KINDS, block_birthdays
from tutti.modules.ausschuss.snapshot import (
    BLOCK_APPOINTMENTS,
    BLOCK_BIRTHDAYS,
    birthday_entry,
)

# Statuses of a meeting in which the blocks may be changed: the ones in which the agenda may be
EDITABLE_MEETING_STATUSES = ("planned", "running", "review")
SERENADE_LABELS = {
    Serenade.UNKNOWN: _l("Offen"),
    Serenade.WANTED: _l("Gewünscht"),
    Serenade.UNWANTED: _l("Nicht gewünscht"),
}
# Statuses a button offers, by origin, in the order shown
INVITATION_BUTTONS = (
    AppointmentStatus.OPEN,
    AppointmentStatus.POLLING,
    AppointmentStatus.ACCEPTED,
    AppointmentStatus.DECLINED,
)
OWN_BUTTONS = (AppointmentStatus.ACCEPTED, AppointmentStatus.CANCELLED)


@dataclass(frozen=True)
class AppointmentRow:
    """An appointment or invitation as a template shows it.

    :param id: Id of the object.
    :param title: Title.
    :param host: Who invites.
    :param location: Place.
    :param starts_on: First day.
    :param ends_on: Last day of a date over several days, ``None`` for one day.
    :param starts_at: Time of the start.
    :param ends_at: Time of the end.
    :param meeting_point: Where the group meets.
    :param meeting_at: When the group meets or leaves.
    :param origin: ``own`` or ``invitation``.
    :param status: ``open``, ``polling``, ``accepted``, ``declined`` or ``cancelled``.
    :param reply_sent: Whether the answer was sent.
    :param terms: Conditions, Markdown.
    :param note: Free note, Markdown; ``None`` in a snapshot.
    :param project_id: Id of the linked project, ``None`` for none or in a snapshot.
    :param project: Name of the project, ``None`` when it is not shown to the reader.
    :param hints: Notes about dates that collide: hint kind and the title of the other date.
    """

    id: uuid.UUID
    title: str
    host: str | None
    location: str | None
    starts_on: date
    ends_on: date | None
    starts_at: time | None
    ends_at: time | None
    meeting_point: str | None
    meeting_at: time | None
    origin: str
    status: str
    reply_sent: bool
    terms: str | None
    note: str | None = None
    project_id: uuid.UUID | None = None
    project: str | None = None
    hints: list[tuple[str, str]] = field(default_factory=list)

    @property
    def is_invitation(self) -> bool:
        """Tells whether the row is an invitation from outside.

        :return: ``True`` for an invitation, ``False`` for an own date.
        """
        return self.origin == "invitation"

    @property
    def answered(self) -> bool:
        """Tells whether the invitation is accepted or declined, so an answer can be sent.

        :return: ``True`` for an invitation with a decision.
        """
        return self.is_invitation and self.status in ("accepted", "declined")


@dataclass(frozen=True)
class BirthdayRow:
    """A birthday as a template shows it.

    :param id: Id of the object.
    :param name: Name of the person.
    :param day: Day of the birthday.
    :param age: Age that is turned.
    :param member_kind: ``active``, ``supporting``, ``honorary`` or ``None``.
    :param gift_amount: Amount of the gift in euros.
    :param serenade: ``wanted``, ``unwanted`` or ``unknown``.
    :param visitors: Who goes there.
    :param done: Whether it is done.
    """

    id: uuid.UUID
    name: str
    day: date
    age: int | None
    member_kind: str | None
    gift_amount: Decimal | None
    serenade: str
    visitors: str | None
    done: bool


@dataclass
class BlockView:
    """What a section with building blocks shows in a meeting.

    :param appointments: Dates ahead and undecided invitations.
    :param birthdays: Birthdays until the next meeting.
    :param editable: Whether the reader may switch statuses and tick birthdays now.
    :param closed: Whether the rows come from closed minutes; these hold no birthdays any more
        (#1112), so an empty block is left out instead of saying there were none.
    :param base: Path of the committee pages of the group, where the buttons post to.
    :param meeting_id: The meeting the blocks belong to, for "Aufgabe daraus" (#597); ``None``
        for a closed one.
    :param labels: Labels of the statuses of a date (``STATUS_LABELS``).
    :param kind_labels: Labels of the kinds of a member (``MEMBER_KINDS``).
    :param serenade_labels: Labels of the statuses of a serenade (``SERENADE_LABELS``).
    :param invitation_buttons: Status buttons of an undecided invitation.
    :param own_buttons: Status buttons of a date the group set up itself.
    """

    appointments: list[AppointmentRow] = field(default_factory=list)
    birthdays: list[BirthdayRow] = field(default_factory=list)
    editable: bool = False
    closed: bool = False
    base: str = ""
    meeting_id: uuid.UUID | None = None
    labels: dict = field(default_factory=lambda: dict(STATUS_LABELS))
    kind_labels: dict = field(default_factory=lambda: dict(MEMBER_KINDS))
    serenade_labels: dict = field(default_factory=lambda: dict(SERENADE_LABELS))
    invitation_buttons: tuple = INVITATION_BUTTONS
    own_buttons: tuple = OWN_BUTTONS


def hint_texts(hints: list[AppointmentHint], own_id: uuid.UUID) -> list[tuple[str, str]]:
    """Reduces the hints of one date to what its row shows.

    :param hints: Hints the date appears in.
    :param own_id: Id of the date.
    :return: Kind of the hint and the title of the other date.
    """
    found = []
    for hint in hints:
        other = hint.second if hint.first.id == own_id else hint.first
        found.append((hint.kind, other.title))
    return found


def appointment_row(
    appointment: CommitteeAppointment,
    *,
    hints: list[tuple[str, str]] | None = None,
    project: str | None = None,
    with_note: bool = True,
) -> AppointmentRow:
    """Builds the row of a live appointment.

    :param appointment: The appointment.
    :param hints: Hints of the row.
    :param project: Name of the project when the reader may see it.
    :param with_note: ``False`` leaves the free note out, as the snapshot does.
    :return: The row.
    """
    return AppointmentRow(
        id=appointment.id,
        title=appointment.title,
        host=appointment.host,
        location=appointment.location,
        starts_on=appointment.starts_on,
        ends_on=appointment.ends_on,
        starts_at=appointment.starts_at,
        ends_at=appointment.ends_at,
        meeting_point=appointment.meeting_point,
        meeting_at=appointment.meeting_at,
        origin=appointment.origin.value,
        status=appointment.status.value,
        reply_sent=appointment.reply_sent,
        terms=appointment.terms,
        note=appointment.note if with_note else None,
        project_id=appointment.link_id,
        project=project,
        hints=hints or [],
    )


def _day(value: Any) -> date | None:
    """Reads a day from the snapshot.

    :param value: ISO text or ``None``.
    :return: The day.
    """
    return date.fromisoformat(value) if value else None


def _time(value: Any) -> time | None:
    """Reads a time of day from the snapshot.

    :param value: ISO text or ``None``.
    :return: The time.
    """
    return time.fromisoformat(value) if value else None


def appointment_row_from_entry(entry: dict[str, Any]) -> AppointmentRow:
    """Builds the row of an appointment from the snapshot or ``snapshot.appointment_entry``.

    :param entry: JSON-compatible fields.
    :return: The row, without note, project and hints.
    """
    return AppointmentRow(
        id=uuid.UUID(str(entry["id"])),
        title=entry["title"],
        host=entry.get("host"),
        location=entry.get("location"),
        starts_on=_day(entry["starts_on"]),  # type: ignore[arg-type]
        ends_on=_day(entry.get("ends_on")),
        starts_at=_time(entry.get("starts_at")),
        ends_at=_time(entry.get("ends_at")),
        meeting_point=entry.get("meeting_point"),
        meeting_at=_time(entry.get("meeting_at")),
        origin=str(entry["origin"]),
        status=str(entry["status"]),
        reply_sent=bool(entry.get("reply_sent")),
        terms=entry.get("terms"),
    )


def birthday_row(birthday: CommitteeBirthday) -> BirthdayRow:
    """Builds the row of a live birthday.

    :param birthday: The birthday.
    :return: The row.
    """
    return birthday_row_from_entry(birthday_entry(birthday))


def birthday_row_from_entry(entry: dict[str, Any]) -> BirthdayRow:
    """Builds the row of a birthday from the snapshot or ``snapshot.birthday_entry``.

    :param entry: JSON-compatible fields.
    :return: The row.
    """
    amount = entry.get("gift_amount")
    return BirthdayRow(
        id=uuid.UUID(str(entry["id"])),
        name=entry["name"],
        day=_day(entry["day"]),  # type: ignore[arg-type]
        age=entry.get("age"),
        member_kind=entry.get("member_kind"),
        gift_amount=None if amount in (None, "") else Decimal(str(amount)),
        serenade=str(entry.get("serenade") or "unknown"),
        visitors=entry.get("visitors"),
        done=bool(entry.get("done")),
    )


def block_view(
    db: Session,
    ctx: GroupContext,
    meeting: CommitteeMeeting,
    blocks: set[str],
    document: dict[str, Any] | None = None,
) -> BlockView:
    """Collects what the building blocks of a meeting show for a reader.

    :param db: Database session.
    :param ctx: Group context of the reader.
    :param meeting: The meeting.
    :param blocks: Blocks the sections of the meeting use; the others are not loaded.
    :param document: ``minutes.minutes`` of a closed meeting: its appointments and birthdays
        come from the snapshot and no buttons are offered. ``None`` reads the live data.
    :return: The rows; the names of projects only for a reader of the organisation.
    """
    base = f"/g/{ctx.group.slug}/committee"
    if not blocks:
        return BlockView(base=base)
    if document is not None:
        return BlockView(
            base=base,
            closed=True,
            appointments=[appointment_row_from_entry(e) for e in document.get("appointments", [])]
            if BLOCK_APPOINTMENTS in blocks
            else [],
            birthdays=[birthday_row_from_entry(e) for e in document.get("birthdays", [])]
            if BLOCK_BIRTHDAYS in blocks
            else [],
        )
    view = BlockView(
        base=base,
        meeting_id=meeting.id,
        editable=ctx.can(WRITE) and meeting.status.value in EDITABLE_MEETING_STATUSES,
    )
    if BLOCK_APPOINTMENTS in blocks:
        live = block_appointments(db, meeting)
        found = overlap_hints(live)
        by_id: dict[uuid.UUID, list[AppointmentHint]] = {}
        for hint in found:
            by_id.setdefault(hint.first.id, []).append(hint)
            by_id.setdefault(hint.second.id, []).append(hint)
        names = project_names(db, ctx.group, live, can_see_projects(ctx))
        view.appointments = [
            appointment_row(
                a,
                hints=hint_texts(by_id.get(a.id, []), a.id),
                project=names.get(a.link_id) if a.link_id else None,
                with_note=False,
            )
            for a in live
        ]
    if BLOCK_BIRTHDAYS in blocks:
        view.birthdays = [birthday_row(b) for b in block_birthdays(db, meeting)]
    return view


def project_choices(db: Session, ctx: GroupContext) -> list[tuple[uuid.UUID, str]]:
    """Lists the projects a reader may link an appointment to.

    :param db: Database session.
    :param ctx: Group context of the reader.
    :return: Id and name by name; empty for a reader who may not see projects.
    """
    if not can_see_projects(ctx):
        return []
    rows = db.execute(
        select(PlanningProject.id, PlanningProject.name)
        .where(PlanningProject.group_id == ctx.group.id)
        .order_by(PlanningProject.name, PlanningProject.id)
    ).all()
    return [(row[0], row[1]) for row in rows]


def task_title_for(appointment: CommitteeAppointment) -> str:
    """Names the task that "Aufgabe daraus" makes out of an appointment or invitation (#597).

    :param appointment: The appointment or invitation.
    :return: "Zusage schicken: <title>" for an accepted invitation, "Absage schicken: <title>" for
        a declined one, "Klären: <title>" otherwise.
    """
    if appointment.origin == AppointmentOrigin.INVITATION:
        if appointment.status == AppointmentStatus.ACCEPTED:
            return _("Zusage schicken: {title}").format(title=appointment.title)
        if appointment.status == AppointmentStatus.DECLINED:
            return _("Absage schicken: {title}").format(title=appointment.title)
    return _("Klären: {title}").format(title=appointment.title)
