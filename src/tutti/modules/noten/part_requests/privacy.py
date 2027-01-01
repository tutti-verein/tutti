# SPDX-License-Identifier: AGPL-3.0-or-later
"""Requests for printed parts of one person: for the information file and for the erasure.

A request hangs on the membership and goes with it. While somebody is still a member the erasure of
the card index deletes their requests: nothing about them has to be kept. A request for a typed
name may be for a namesake, it is only pointed out. The information (Art. 15 GDPR) names both.
"""

import uuid
from collections.abc import Collection

from sqlalchemy import ColumnElement, Select, func, select
from sqlalchemy.orm import Session

from tutti.disclosure import Missing, Part, Section, Subject, not_allowed, row
from tutti.erasure import ErasureSource, Found, shown_details
from tutti.i18n import _, ngettext, pgettext
from tutti.models import Group, Membership, PartRequest
from tutti.modules.noten.access import WRITE
from tutti.modules.noten.part_requests.service import REASON_LABELS, STATUS_LABELS

REQUESTS = "part_requests"
UNLINKED = "part_requests_unlinked"


def _requests(*where: ColumnElement[bool]) -> Select[tuple[PartRequest]]:
    """Selects requests, the latest first.

    :param where: Conditions on ``PartRequest``.
    :return: The query, reading the rows as they are now.
    """
    return (
        select(PartRequest)
        .where(*where)
        .order_by(PartRequest.created_at.desc(), PartRequest.id)
        .execution_options(populate_existing=True)
    )


def _of_login(user_id: uuid.UUID) -> ColumnElement[bool]:
    """Selects the requests of the memberships of a login.

    :param user_id: The login.
    :return: Condition on ``PartRequest``.
    """
    return PartRequest.membership_id.in_(select(Membership.id).where(Membership.user_id == user_id))


def _by_name(name: str) -> tuple[ColumnElement[bool], ...]:
    """Selects requests for a typed name.

    :param name: First and last name.
    :return: Conditions on ``PartRequest``.
    """
    return (
        PartRequest.membership_id.is_(None),
        func.lower(PartRequest.person_name) == name.lower(),
    )


def _find(db: Session, subject: Subject) -> list[Found]:
    """Looks for the requests of a person in all groups of the club.

    :param db: Database session.
    :param subject: The person.
    :return: Those of their login and those with nothing but the name.
    """
    in_club = PartRequest.group_id.in_(
        select(Group.id).where(Group.account_id == subject.account_id)
    )
    mine = (
        db.scalars(_requests(in_club, _of_login(subject.user_id))).all() if subject.user_id else []
    )
    named = db.scalars(_requests(in_club, *_by_name(subject.name))).all() if subject.name else []
    allowed = subject.can(WRITE)

    def details(of: Collection[PartRequest]) -> tuple[str, ...]:
        """Names the pieces the member who asks sees in the list of their group.

        :param of: The requests.
        :return: The titles, empty without the right.
        """
        shown = [each.piece_title for each in of if allowed and each.group_id == subject.group.id]
        return shown_details(shown, len(of))

    return [
        Found(REQUESTS, len(mine), _("Sie werden gelöscht."), details=details(mine)),
        Found(
            UNLINKED,
            len(named),
            _(
                "Der Name ist gleich, eine Verbindung zur Mitgliederkartei gibt es nicht. "
                "Diese Anfragen werden nicht automatisch geändert, bitte selbst prüfen."
            ),
            stays=True,
            details=details(named),
        ),
    ]


def _clear(db: Session, subject: Subject, _remove: Collection[str]) -> None:
    """Deletes the requests of the login of a person.

    :param db: Database session, the groups are locked.
    :param subject: The person.
    :param _remove: Unused, they are deleted in any case.
    """
    if subject.user_id is None:
        return
    groups = select(Group.id).where(Group.account_id == subject.account_id)
    for request in db.scalars(
        _requests(PartRequest.group_id.in_(groups), _of_login(subject.user_id))
    ):
        db.delete(request)
    db.flush()


def _counted(key: str, count: int) -> str:
    """Names a number of requests.

    :param key: ``REQUESTS`` or ``UNLINKED``.
    :param count: The number.
    :return: Text in the language of the request.
    """
    if key == UNLINKED:
        text = ngettext(
            "%(count)s Notenanfrage mit gleichem Namen",
            "%(count)s Notenanfragen mit gleichem Namen",
            count,
        )
    else:
        text = ngettext("%(count)s Notenanfrage", "%(count)s Notenanfragen", count)
    return text % {"count": count}


def with_requests(loans: ErasureSource) -> ErasureSource:
    """Adds the requests to what the module erases already.

    :param loans: The hook for the loans of score sets.
    :return: The hook for ``ModuleSpec.erasure``.
    """

    def find(db: Session, subject: Subject) -> list[Found]:
        """Looks for loans and requests.

        :param db: Database session.
        :param subject: The person.
        :return: What was found.
        """
        return [*loans.find(db, subject), *_find(db, subject)]

    def clear(db: Session, subject: Subject, remove: Collection[str]) -> None:
        """Clears loans and requests.

        :param db: Database session.
        :param subject: The person.
        :param remove: Keys to delete altogether.
        """
        loans.clear(db, subject, remove)
        _clear(db, subject, remove)

    def counted(key: str, count: int) -> str:
        """Names a number of loans or requests.

        :param key: The key of the finding.
        :param count: The number.
        :return: Text in the language of the request.
        """
        return (_counted if key in (REQUESTS, UNLINKED) else loans.counted)(key, count)

    return ErasureSource(find, clear, counted, loans.removable)


def disclosure(db: Session, subject: Subject) -> Part:
    """Hands over the requests of a person in the group of the member who asks.

    :param db: Database session.
    :param subject: The person.
    :return: The requests of the login and those for the same typed name.
    """
    title = _("Notenanfragen")
    if not subject.can(WRITE):
        return Part(missing=(Missing(title, not_allowed()),))
    here = PartRequest.group_id == subject.group.id
    found = list(db.scalars(_requests(here, *_by_name(subject.name)))) if subject.name else []
    if subject.user_id is not None:
        found = [*db.scalars(_requests(here, _of_login(subject.user_id))), *found]
    rows = tuple(
        row(
            ("title", pgettext("Noten", "Stück"), each.piece_title),
            ("part", _("Stimme"), each.part_label),
            ("reason", _("Grund"), str(REASON_LABELS[each.reason])),
            ("note", _("Bemerkung"), each.note),
            ("status", _("Status"), str(STATUS_LABELS[each.status])),
            ("answer", _("Nachricht"), each.answer),
            ("created_at", _("Angefragt am"), each.created_at),
        )
        for each in found
    )
    return Part(sections=(Section("part_requests", title, rows),))
