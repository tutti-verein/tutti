# SPDX-License-Identifier: AGPL-3.0-or-later
"""What the committee holds about a person, for the information file of the card index (#1067).

A birthday the committee looks after has no link to the card index, only a name and a day. It is
found by both, so a namesake with another birthday stays out. Needs ``ausschuss.lesen`` and only
looks at the group the information is asked for in: the right does not reach the committee of
another one. Minutes
and topics are free text that may name anybody, letters name people of other clubs without a link
(#1433); the file says so instead of searching them.
"""

from sqlalchemy import exists, select
from sqlalchemy.orm import Session

from tutti.disclosure import Missing, Part, Section, Subject, not_allowed, row
from tutti.i18n import _
from tutti.models import CommitteeBirthday, Group
from tutti.modules.ausschuss.access import READ
from tutti.modules.ausschuss.birthdays import of_person


def disclosure(db: Session, subject: Subject) -> Part:
    """Gathers the birthdays the committee of the group looks after for a person.

    :param db: Database session.
    :param subject: The person.
    :return: The part of the committee.
    """
    if not subject.can(READ):
        what = _("Ausschuss: Geburtstage, Protokolle, Themen und Schreiben")
        return Part(missing=(Missing(what, not_allowed()),))
    missing = [
        Missing(
            _("Ausschuss: Protokolle und Themen"),
            _("Freitexte werden nicht durchsucht. Bitte dort nach dem Namen suchen."),
        ),
        Missing(
            _("Ausschuss: Schreiben"),
            _("Sie sind mit keiner Person verknüpft. Bitte dort nach dem Namen suchen."),
        ),
    ]
    if _has_other_groups(db, subject):
        missing.append(
            Missing(
                _("Ausschuss: Geburtstage der anderen Gruppen"),
                _("Gesucht wird nur in der Gruppe, in der die Auskunft abgerufen wird."),
            )
        )
    if subject.birth_date is None:
        missing.append(
            Missing(
                _("Ausschuss: Geburtstage"),
                _("Ohne Geburtsdatum in der Kartei lassen sie sich nicht zuordnen."),
            )
        )
        return Part(missing=tuple(missing))
    birthdays = db.scalars(
        select(CommitteeBirthday)
        .where(
            CommitteeBirthday.group_id == subject.group.id,
            of_person(subject.name, subject.birth_date),
        )
        .order_by(CommitteeBirthday.day)
    ).all()
    section = Section(
        "committee_birthdays",
        _("Geburtstage im Ausschuss"),
        tuple(
            row(
                ("name", _("Name"), entry.name),
                ("day", _("Tag"), entry.day),
                ("age", _("Alter"), entry.age),
                ("member_kind", _("Art der Mitgliedschaft"), entry.member_kind),
                ("gift_amount", _("Betrag des Geschenks"), entry.gift_amount),
                ("serenade", _("Ständchen"), entry.serenade.value),
                ("visitors", _("Besuch"), entry.visitors),
                ("done", _("Erledigt"), entry.done),
            )
            for entry in birthdays
        ),
    )
    return Part((section,), tuple(missing))


def _has_other_groups(db: Session, subject: Subject) -> bool:
    """Tells whether the club has more groups than the one the member asks from.

    :param db: Database session.
    :param subject: The person.
    :return: Whether there are other groups.
    """
    return bool(
        db.scalar(
            select(
                exists().where(Group.account_id == subject.account_id, Group.id != subject.group.id)
            )
        )
    )
