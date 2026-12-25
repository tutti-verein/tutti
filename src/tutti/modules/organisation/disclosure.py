# SPDX-License-Identifier: AGPL-3.0-or-later
"""What the helper card index holds about a person, for the information file (#724, #1067).

Helper cards of the person in all groups of the club, the same as for the erasure
(``erasure.cards_of``, #1234), with the requests, shifts, duties of
the shift plan and what was promised to bring. The one
who asks may edit the card index of the members, which is where these people come from; no right
in this module is needed, as it was before the module handed over its part itself.
"""

from sqlalchemy import select
from sqlalchemy.orm import Session

from tutti.disclosure import Part, Section, Subject, row
from tutti.i18n import _
from tutti.models import (
    Group,
    PlanningBringCategory,
    PlanningBringPledge,
    PlanningPerson,
    PlanningProject,
    PlanningRequest,
    PlanningShift,
    PlanningShiftAssignment,
    PlanningShiftDay,
    PlanningShiftRole,
)
from tutti.modules.organisation.erasure import cards_of


def disclosure(db: Session, subject: Subject) -> Part:
    """Gathers the helper cards of a person, their requests and shifts.

    :param db: Database session.
    :param subject: The person.
    :return: The part of the organisation, empty for somebody who never helped.
    """
    groups = {
        group.id: group.name
        for group in db.scalars(select(Group).where(Group.account_id == subject.account_id))
    }
    helpers = db.scalars(select(PlanningPerson).where(cards_of(subject))).all()
    helper_ids = {h.id for h in helpers}
    if not helper_ids:
        return Part()
    out = []
    out.append(
        Section(
            "helpers",
            _("Helferkartei"),
            tuple(
                row(
                    ("group", _("Gruppe"), groups.get(h.group_id, "")),
                    ("phone", _("Telefon"), h.phone),
                    ("email", _("E-Mail"), h.email),
                    ("circle", _("Kreis"), h.circle),
                    ("affiliation", _("Herkunft"), h.affiliation),
                    ("note", _("Notiz"), h.note),
                )
                for h in helpers
            ),
        )
    )
    requests = db.execute(
        select(PlanningRequest, PlanningProject.name)
        .join(PlanningProject, PlanningProject.id == PlanningRequest.project_id)
        .where(PlanningRequest.person_id.in_(helper_ids), PlanningRequest.group_id.in_(groups))
        .order_by(PlanningRequest.created_at)
    ).all()
    out.append(
        Section(
            "helper_requests",
            _("Helferanfragen"),
            tuple(
                row(
                    ("project", _("Projekt"), name),
                    ("status", _("Antwort"), request.status.value),
                    ("requested_on", _("Angefragt am"), request.requested_on),
                    ("note", _("Notiz"), request.note),
                    ("shifts", _("Schichten"), request.shifts),
                    ("wishes", _("Wünsche"), request.wishes),
                )
                for request, name in requests
            ),
        )
    )
    shifts = db.execute(
        select(PlanningShiftAssignment, PlanningShift, PlanningShiftDay, PlanningProject.name)
        .join(PlanningShift, PlanningShift.id == PlanningShiftAssignment.shift_id)
        .join(PlanningShiftDay, PlanningShiftDay.id == PlanningShift.day_id)
        .join(PlanningProject, PlanningProject.id == PlanningShift.project_id)
        .where(PlanningShiftAssignment.person_id.in_(helper_ids))
        .order_by(PlanningShiftDay.day, PlanningShift.starts_at)
    ).all()
    out.append(
        Section(
            "helper_shifts",
            _("Helfereinsätze"),
            tuple(
                row(
                    ("project", _("Projekt"), name),
                    ("day", _("Tag"), day.day),
                    ("starts_at", _("Beginn"), shift.starts_at.strftime("%H:%M")),
                    ("label", _("Schicht"), shift.label),
                    (
                        "ends_at",
                        _("Ende"),
                        shift.ends_at.strftime("%H:%M") if shift.ends_at else "",
                    ),
                    ("tentative", _("Vorläufig"), assignment.tentative),
                )
                for assignment, shift, day, name in shifts
            ),
        )
    )
    roles = db.execute(
        select(PlanningShiftRole, PlanningShiftDay.day, PlanningProject.name)
        .join(PlanningShiftDay, PlanningShiftDay.id == PlanningShiftRole.day_id)
        .join(PlanningProject, PlanningProject.id == PlanningShiftRole.project_id)
        .where(PlanningShiftRole.person_id.in_(helper_ids))
        .order_by(PlanningShiftDay.day)
    ).all()
    out.append(
        Section(
            "helper_roles",
            _("Verantwortung im Schichtplan"),
            tuple(
                row(
                    ("project", _("Projekt"), name),
                    ("day", _("Tag"), day),
                    ("kind", _("Art"), entry.kind.value),
                    ("role", _("Funktion"), entry.role),
                )
                for entry, day, name in roles
            ),
        )
    )
    pledges = db.execute(
        select(PlanningBringPledge, PlanningBringCategory.name, PlanningProject.name)
        .join(PlanningBringCategory, PlanningBringCategory.id == PlanningBringPledge.category_id)
        .join(PlanningProject, PlanningProject.id == PlanningBringCategory.project_id)
        .where(PlanningBringPledge.person_id.in_(helper_ids))
        .order_by(PlanningBringPledge.created_at)
    ).all()
    out.append(
        Section(
            "bring_pledges",
            _("Mitbringliste"),
            tuple(
                row(
                    ("project", _("Projekt"), project),
                    ("category", _("Kategorie"), category),
                    ("variety", _("Sorte"), pledge.variety),
                    ("quantity", _("Menge"), pledge.quantity),
                    ("hint", _("Hinweis"), pledge.hint),
                )
                for pledge, category, project in pledges
            ),
        )
    )
    return Part(tuple(out))
