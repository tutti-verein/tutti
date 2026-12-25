# SPDX-License-Identifier: AGPL-3.0-or-later
"""Forms that notice when somebody else saved the same thing meanwhile (#1052).

A form sends every field back, also those nobody touched. Without a check, whoever saves last
silently takes back what somebody else changed while the form was open. So the form carries a
fingerprint of the values it was filled with. When the stored values are others by then, it comes
back with everything typed and a message; saving once more replaces them knowingly.

Fields that lists change with a quick tick (the status of a task) are no conflict: they are only
written when the person changed them in this form. The API needs none of this, its changes name
only the fields they mean.
"""

import json
import uuid
from collections.abc import Callable
from typing import ClassVar, Protocol, Self

from pydantic import BaseModel, Field
from sqlalchemy.orm import Session
from sqlalchemy.orm.exc import ObjectDeletedError

from tutti.change_seq import lock_groups
from tutti.error_codes import is_outdated
from tutti.fingerprint import fingerprint
from tutti.groups.routes import not_found
from tutti.i18n import N_, _
from tutti.modules.organisation.service import PlanningError

CHANGED_MEANWHILE = N_(
    "Inzwischen wurde hier etwas anderes gespeichert. Deine Eingaben stehen noch da. Speicherst du "
    "noch einmal, ersetzen sie den gespeicherten Stand."
)


class SeenForm(BaseModel):
    """A form that knows the stored values it was filled with.

    ``organisation/_seen.html`` sends both fields along. A form without them (a new object, a page
    from before an update) is saved without the check.
    """

    # Fields a quick tick changes as well
    QUICK: ClassVar[tuple[str, ...]] = ()

    seen: str = Field("", max_length=40)
    seen_quick: str = Field("", max_length=500)

    def stamped(self) -> Self:
        """Notes the values the form holds now as those the person sees.

        :return: The form itself.
        """
        values = self._entered()
        self.seen_quick = json.dumps([values.pop(name) for name in self.QUICK])
        self.seen = fingerprint(values)
        return self

    def same_as(self, other: Self) -> bool:
        """Tells whether both forms hold the same values, apart from what a browser adds.

        :param other: The other form.
        :return: ``True`` when saving one after the other changes nothing.
        """
        return _plain(self._entered()) == _plain(other._entered())

    def _entered(self) -> dict[str, object]:
        """Reads the values without the two notes about what was seen.

        :return: Value by field.
        """
        return self.model_dump(mode="json", exclude={"seen", "seen_quick"})


def refuse_stale[Form: SeenForm](
    db: Session, group_id: uuid.UUID, form: Form, stored: Callable[[], Form]
) -> None:
    """Refuses a form when the stored values are no longer those it was filled with.

    Call it before the first change. The group stays locked until the transaction ends, so of two
    people saving at the same moment the second one is told.

    :param db: Database session; everything loaded is read anew.
    :param group_id: The group of the object.
    :param form: The sent form; quick fields the person left alone take over the stored value.
    :param stored: Fills a form with the values stored now.
    :raises PlanningError: with the field ``form``; the form then knows the new state, so sending
        it again is accepted.
    :raises HTTPException: 404 when the object was deleted meanwhile.
    """
    if not form.seen:
        return
    lock_groups(db, [group_id])
    db.expire_all()
    try:
        current = stored().stamped()
    except ObjectDeletedError as error:
        raise not_found() from error
    if form.QUICK:
        shown = [getattr(form, name) for name in form.QUICK]
        for name, value, before in zip(form.QUICK, shown, _quick(form), strict=False):
            if value == before:
                setattr(form, name, getattr(current, name))
        form.seen_quick = current.seen_quick
    if form.seen != current.seen:
        form.seen = current.seen
        # Sent twice (double click, back button): what is stored is what this form says
        if form.same_as(current):
            return
        raise PlanningError(_(CHANGED_MEANWHILE), "form")


class VersionedForm(Protocol):
    """A form that carries the version of the object it was opened on instead of a fingerprint."""

    version: str


def outdated(error: PlanningError, form: VersionedForm, version: int) -> dict[str, str]:
    """Prepares a form with a version to be sent again after somebody else saved (#1307).

    Only then the form takes over the version of now: the message says that saving once more
    replaces the stored state and links to it. After any other mistake it keeps the version it was
    opened on, or the second try would replace a change nobody was told about.

    :param error: What the service refused.
    :param form: The sent form, gets the version of now.
    :param version: The version stored now.
    :return: The message for ``organisation/_outdated.html`` by the name ``outdated``, empty when
        the refusal has another reason.
    """
    if not is_outdated(error):
        return {}
    form.version = str(version)
    return {"outdated": _(CHANGED_MEANWHILE)}


def _plain(value: object) -> object:
    """Evens out line breaks and blanks at the edges, which the service drops as well.

    :param value: Text, list or mapping of a form.
    :return: The value to compare.
    """
    if isinstance(value, str):
        return value.replace("\r\n", "\n").strip()
    if isinstance(value, list):
        return [_plain(each) for each in value]
    if isinstance(value, dict):
        return {key: _plain(each) for key, each in value.items()}
    return value


def _quick(form: SeenForm) -> list[object]:
    """Reads the quick fields as the person saw them.

    :param form: The sent form.
    :return: Their values, empty for a text this app did not write.
    """
    try:
        values = json.loads(form.seen_quick or "[]")
    except ValueError:
        return []
    return values if isinstance(values, list) else []
