# SPDX-License-Identifier: AGPL-3.0-or-later
"""Kinds of objects a module lends, as the core sees them.

A module lists its kinds in ``ModuleSpec.loan_kinds``. The core handles loans of every kind the
same way and asks the module only for what it cannot know: whether an object belongs to the group
and how it is named and linked. This file imports nothing of the modules, so the module registry
can use it.
"""

import uuid
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from typing import TYPE_CHECKING

from sqlalchemy.orm import Session

from tutti.i18n import _l

if TYPE_CHECKING:
    from tutti.access import GroupContext


@dataclass(frozen=True)
class LoanObject:
    """How an object that can be lent is shown.

    :param label: Name in lists (``A-12 Böhmischer Traum``).
    :param path: Path of its page below ``/g/{slug}``, starting with a slash.
    """

    label: str
    path: str


@dataclass(frozen=True)
class Stock:
    """An object that goes out in parts, as its module counts it (#483).

    :param quantity: Number of units the group owns, issued ones included.
    :param unit: German unit (``Stück``, ``Paar``).
    """

    quantity: int
    unit: str


def counted_label(quantity: int, label: str) -> str:
    """Names a loan of several units in lists and on printed lines.

    :param quantity: Units of the loan.
    :param label: How the object is shown (``K-001 Krawatte``).
    :return: ``2 × K-001 Krawatte``, the label alone for one unit.
    """
    return f"{quantity} × {label}" if quantity > 1 else label


@dataclass(frozen=True)
class TermsScope:
    """One area with its own loan terms, printed on the slip (#419).

    The group keeps one text per scope (``loans.terms``); a module names its scopes on its loan
    kinds, so the core never knows the areas of a module.

    :param key: Stable key, stored with the text (``noten``, ``inventar.instrument``).
    :param label: German name on the page and on the slip (``Noten``, ``Instrumente``).
    :param permission: Permission needed to change the text of the scope.
    :param former_keys: Keys the scope had before (a renamed area, #466); an account export
        written then still imports, the text lands under ``key``.
    """

    key: str
    label: str
    permission: str
    former_keys: tuple[str, ...] = ()


@dataclass(frozen=True)
class LoanKind:
    """One kind of object that can be lent.

    :param key: Stored kind, ``<module>.<object>`` (``noten.score_set``); the same key as in the
        history, because every loan is also an event there.
    :param label: German name of the object (``Notensatz``).
    :param permission: Permission needed to lend, extend and take back, and to see who has it.
    :param describe: Looks up objects of a group by id and returns how they are shown; an id
        missing from the result does not belong to the group (or no longer exists).
    :param status_note: One sentence for the form on what lending changes on the object.
    :param verb: German infinitive of the action, lower case (``ausleihen``, ``ausgeben``); the
        form and the messages use it.
    :param done: German participle of it (``ausgeliehen``, ``ausgegeben``).
    :param note_placeholder: Example for the note of a new loan.
    :param check: Tells why an object of the group cannot be lent right now (a German message),
        ``None`` when it can; for objects that are only lendable in some states (a retired item,
        an entry with a quantity). Without it every object ``describe`` finds can be lent.
    :param owner_of: Returns the group that owns an object, for kinds whose objects other groups
        may lend (shared inventory): the events go into the history of the owner, so its page
        shows every loan. ``None`` for an unknown object. Without it the lending group owns it.
    :param companions: Returns the objects that belong to an object and go out with it (the
        parts of a set, #211), as the lending group sees them, in the order to show them. The
        forms offer to lend and take them back together (``issue_companions``,
        ``return_companions``); each keeps its own loan. Without it an object goes out alone.
    :param slip_title: Heading of the printed slip (#340), ``Leihschein`` or ``Ausgabeschein``.
    :param slip_details: Returns a short line per object for the slip (#422), printed small below
        its label: what identifies the very piece handed over, such as maker, model and serial
        number of an instrument or the size of a clothing part. Called with the lending group and
        the ids of the objects on the slip, companions included; only data the lending group may
        see anyway, never purchase data. An id missing from the result or an empty text gives no
        line. Without it the slip shows the labels only (scores).
    :param terms_scopes: Areas of the kind with loan terms of their own (#419), in the order the
        page and the slip show them. Empty for a kind without terms.
    :param terms_scope_of: Returns the scope key of each object, for kinds with several scopes
        (the areas of the inventory). Called with the lending group and the ids of the objects
        on the slip; an id missing from the result has no terms. Without it the first scope of
        ``terms_scopes`` holds for every object.
    :param confirmable: Whether a member who got an object confirms its receipt and the loan
        terms in the app (#421, ``service.confirm_loan``); lists and the page of the object show
        the state to those who lend. Off for kinds without such a page for members (scores).
    :param own_permission: Permission with which a recipient sees the names of their own objects
        of this kind (#424, the profile before leaving); without it they see only the number.
        ``None`` shows the names to every recipient.
    :param plural: German plural of ``label`` (``Notensätze``), for counts in warnings such as
        the one before removing a member (#424); empty means the label is used for every count.
    :param search: Finds objects of a group by a typed text, for adding them to the issue of
        several objects at once (#435): called with the lending group, the text and the most
        results, returns how each found object is shown, best first. Only objects ``describe``
        finds as well. Without it the page takes only objects chosen in a list.
    :param stocks: Returns the objects among some ids that are stocks (40 ties, #483) with their
        number of units and unit; a single object is missing from the result. With ``lock`` the
        rows of the objects are locked, so two issues at once cannot both count the same free
        units. Called with the ids and ``lock``. A stock goes out in parts, several open loans at
        once, each with a quantity. Without it every object is single.
    :param write_off: Lowers the stock of an object by a number of lost units (#483,
        ``service.write_off_loan``); raises ``ValueError`` with a German message when the object
        has fewer units or is gone (``owner_of`` finds none). Called with the object id and the
        number. Without it nothing is written off.
    :param may_write_off: Tells whether the user may write units of an object off, which changes
        the object itself and so needs more than the right to lend it (#483; inventory: change
        the item, with level ``write`` for a shared one). Called with the group context and the
        object id. Without it the right to lend is enough.
    :param lock: Locks an object until the end of the transaction and tells whether it still exists
        (#1085), so nobody deletes it while it is being issued; the module's deletion takes the
        same lock. Called with the object id. For kinds without ``stocks``, whose lock does the
        same. Without it an object can be deleted at the very moment it goes out.
    :param reservable: Whether other modules may reserve objects of the kind for a period (#453,
        ``ReservationSource``); a reserved object does not go out to others in that period.
    :param override_permission: Permission of the kind's own module that may issue an object
        despite a reservation or cancel the reservation (inventory: ``inventar.schreiben``),
        besides the permission the reserving module names. ``None`` leaves it to that module.
    :param unavailable: Tells which objects cannot be used right now and why, for the hints on a
        reservation (#453): called with the group and the ids, returns a short German text by id
        (``in Reparatur``). Loans are counted by the core itself. Without it only loans count.
    :param issue_title: Heading of the form that lends one object, as a whole phrase
        (``Notensatz ausleihen``), so each language orders and cases it itself (#580). Required,
        because a heading composed from ``label`` and ``verb`` cannot be translated.
    :param issue_title_plural: Heading of the pages that lend several objects at once
        (``Notensätze ausleihen``); required like ``issue_title``.
    :param label_in_text: ``label`` as it stands inside a sentence (``lazy_pgettext`` with the
        context ``in a sentence``), such as ``Gegenstand suchen`` on the reservation form, which
        English writes ``Search item`` (#580); required like ``issue_title``.
    :param plural_in_text: ``plural`` as it stands inside a sentence (``lazy_pgettext`` with the
        context ``in a sentence``), because English writes the noun in lower case there and
        German does not (#580); required like ``issue_title``.
    """

    key: str
    label: str
    permission: str
    describe: Callable[[Session, uuid.UUID, Collection[uuid.UUID]], Mapping[uuid.UUID, LoanObject]]
    # Required: a heading composed from label and verb reads "issue Item" in English (#580)
    issue_title: str
    issue_title_plural: str
    label_in_text: str
    plural_in_text: str
    status_note: str = ""
    verb: str = field(default_factory=lambda: _l("ausleihen"))
    done: str = field(default_factory=lambda: _l("ausgeliehen"))
    note_placeholder: str = ""
    check: Callable[[Session, uuid.UUID, uuid.UUID], str | None] | None = None
    owner_of: Callable[[Session, uuid.UUID], uuid.UUID | None] | None = None
    companions: Callable[[Session, uuid.UUID, uuid.UUID], Mapping[uuid.UUID, LoanObject]] | None = (
        None
    )
    slip_title: str = field(default_factory=lambda: _l("Leihschein"))
    slip_details: (
        Callable[[Session, uuid.UUID, Collection[uuid.UUID]], Mapping[uuid.UUID, str]] | None
    ) = None
    terms_scopes: tuple[TermsScope, ...] = ()
    terms_scope_of: (
        Callable[[Session, uuid.UUID, Collection[uuid.UUID]], Mapping[uuid.UUID, str]] | None
    ) = None
    confirmable: bool = False
    own_permission: str | None = None
    plural: str = ""
    search: Callable[[Session, uuid.UUID, str, int], Mapping[uuid.UUID, LoanObject]] | None = None
    stocks: Callable[[Session, Collection[uuid.UUID], bool], Mapping[uuid.UUID, Stock]] | None = (
        None
    )
    write_off: Callable[[Session, uuid.UUID, int], None] | None = None
    may_write_off: "Callable[[Session, GroupContext, uuid.UUID], bool] | None" = None
    lock: Callable[[Session, uuid.UUID], bool] | None = None
    reservable: bool = False
    override_permission: str | None = None
    unavailable: (
        Callable[[Session, uuid.UUID, Collection[uuid.UUID]], Mapping[uuid.UUID, str]] | None
    ) = None

    def issue_heading(self, several: bool = False) -> str:
        """Gives the heading of a page that lends objects of this kind.

        :param several: ``True`` for the pages that lend several objects at once.
        :return: ``Gegenstand ausgeben`` or ``Gegenstände ausgeben`` in the language of the
            request.
        """
        return str(self.issue_title_plural if several else self.issue_title)

    def objects_in_text(self) -> str:
        """Names objects of this kind inside a sentence.

        :return: ``Gegenstände`` in German, ``items`` in English.
        """
        return str(self.plural_in_text)

    def counted(self, count: int) -> str:
        """Writes a number of objects of this kind in the language of the request.

        :param count: How many objects.
        :return: ``1 Notensatz``, ``2 Notensätze``; ``1 score set``, ``2 score sets`` in English.
        """
        return f"{count} {self.label_in_text if count == 1 else self.plural_in_text}"

    @property
    def module(self) -> str:
        """Key of the module the kind belongs to.

        :return: The part of the key before the first dot.
        """
        return self.key.split(".", 1)[0]


@dataclass(frozen=True)
class Reservation:
    """An object reserved for a period by another module (#453), as the core sees it.

    :param id: Id of the reservation in the module that keeps it.
    :param group_id: Group that made the reservation (the group of the project).
    :param kind: Loan kind of the object (``inventar.item``).
    :param object_id: Id of the object.
    :param quantity: Units reserved, 1 for a single object; of a stock as many as needed.
    :param starts_on: First day of the period.
    :param ends_on: Last day of the period, never before ``starts_on``.
    :param title: What the object is reserved for, e.g. the name of the project.
    :param path: Page of that below ``/g/{slug}`` of ``group_id``, starting with a slash.
    :param owner_id: Id of what the object is reserved for (the project), for clients of the API.
    """

    id: uuid.UUID
    group_id: uuid.UUID
    kind: str
    object_id: uuid.UUID
    quantity: int
    starts_on: date
    ends_on: date
    title: str
    path: str
    owner_id: uuid.UUID


@dataclass(frozen=True)
class ReservationSource:
    """What a module offers that reserves objects of other modules (#453, ``ModuleSpec``).

    The core asks every source before an object goes out (``tutti.loans.reservations``): a
    reservation is a real one, nobody else gets the object in its period unless somebody with
    the right overrides it.

    :param label: German name of what reserves (``Projekt``), for messages.
    :param override_permission: Permission of the reserving module that may issue despite one of
        its reservations or cancel it (``organisation.schreiben``), in the group that made it.
    :param find: Returns the reservations of some objects of a kind that touch a period, of every
        group: called with the kind, the ids, the first day and the last day (``None`` for an
        open end). The core keeps only those of groups that have the module on.
    :param cancel: Removes one reservation of a group: called with the group id and the id of the
        reservation, returns ``False`` when the group has no such reservation. The caller commits.
    """

    label: str
    override_permission: str
    find: Callable[[Session, str, Collection[uuid.UUID], date, date | None], Sequence[Reservation]]
    cancel: Callable[[Session, uuid.UUID, uuid.UUID], bool]
