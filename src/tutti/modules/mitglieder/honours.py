# SPDX-License-Identifier: AGPL-3.0-or-later
"""Honours of the card index (#717): catalogue, honours of a person and the ones falling due.

Three parts that belong together.

**Catalogue** (``register_honours``): the honours a club hands out, each with a name, an issuer
(association, club, district), a rule and an order. The rule is a basis (active years, years of
membership, years in a function, or none) and a number of years. Names are unique per club
ignoring case; an honour in use cannot be deleted, only archived. ``create_default_honours``
offers the usual steps of an association and of a club under neutral names.

**Honours of a person** (``register_person_honours``): planned for a year or awarded on a day,
with the occasion, a remark and the certificate as a file in the store (below the folder of the
person, so deleting the person or the account takes it with it; its size counts in the storage of
the account). A person holds an honour once. Every change writes an event to the history of the
person: the honour and the state, never more.

**Falling due** (``due_honours``): for a year ``X`` the day of reckoning is 31 December of ``X``.
A person reaches an honour when the time of the basis up to that day makes ``years`` full calendar
years, so joining on 1 January 2017 gives 10 years at the end of 2026. Dividing by 365.25 would
miss that by a day. Every period without a gap counts its own calendar years; the days left over
from several of them are added and make a further year when they are at least as many as the last
years before the day of reckoning had (``_reckoned``). The basis counts

* ``active_years``: the status periods flagged ``counts_for_honours`` (#712),
* ``member_years``: all status periods of a member, the flag does not matter,
* ``function_years``: the periods of the chosen functions, of any function without a choice.
  Several functions count together (#1454): held one after the other they add up, held at the same
  time they count once,
* ``supporting_years`` (#1404): the periods of a supporting member by the meaning of the status,
  and those of an honorary member as far as the person was not active at the same time,
* ``conditions`` (#1441): all years of membership like ``member_years``, and beside them the years
  in the functions chosen for the honour. The honour has up to ``MAX_CONDITIONS`` conditions of
  years of membership and, if wanted, years in office, and one of them is enough. Offices held at
  the same time count once. Offices in a former club look like the own ones, so ``own_club_only``
  does not touch them,
* ``total_years`` (#1404): the active years and the supporting years together, for somebody with
  at least ``min_active_years`` active ones. What counts as supporting is never an active year
  here, whatever its flag says.

Overlaps count once and a gap counts not at all (``active_years.years_of``). The statuses
"Ausgetreten" and "Verstorben" never count, the non-member statuses (Extern, Aushilfe, Gast)
do not count for the years of membership. Only people who are still in the club on the day
or who left in that year are listed, never a person with the status "Verstorben" by then. An
honour already awarded or planned for the person is not listed again, and a step is not listed
when a higher one of the same series (same issuer, basis and choice of functions) was awarded. An
honour with ``max_years_after_end`` is only listed while the last counted day lies at most so many
years before the day of reckoning. Nobody who wants no further honours (``no_honours``, #1410) is
listed, whatever their status is; what was awarded or planned for them stays, and entering an
honour by hand works.

A status can stand for the time in another club of the association (``RegisterValue.other_club``,
#1440). It counts like any other, but an honour with ``own_club_only`` leaves it out: the years, the
active ones a rule asks for and whether the person is still in the club go by the own club alone.
Two settings of the club (``honour_settings.py``) take more out of the list: an awarded active
honour can stand for the supporting steps of its issuer up to the same years, and honorary members
can be done with the honours of the club (#1442) as soon as the status is entered, even if it
starts later. What is planned stays, ``DueResult.settled`` names it.

An honour with ``grants_honorary`` is the honorary membership itself (#1441). It is suggested only
to members of the club on the day of reckoning who never were honorary members, and it is no step
of a series: it neither replaces the other honours nor do they replace it. The status is entered by
hand after the resolution (``honorary.py``).

The last two bases are for people who are supporting or honorary members and not active on the day
of reckoning (or on their last day, when they left in that year). Of each of the two series only the
highest step reached is listed, and per issuer only the step of the whole membership when both are
reached: one ceremony, one honour. A step of the whole membership that was awarded also stands for
the supporting steps up to the same number of years. The older bases list every step reached.

The outputs
of a year (order list, laudation sheet, topic) take ``ceremony_entries``: the ones falling due
and every honour planned for the year, also one without a rule, archived or not reached.
Planning, awarding and unplanning work on a selection of ``(person, honour)`` pairs in one step:
every pair is checked first, a refusal changes nothing. Nothing here commits; the caller owns the
transaction.
"""

import secrets
import uuid
from collections import defaultdict
from collections.abc import Collection, Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, replace
from datetime import date, timedelta
from typing import Any, BinaryIO, NamedTuple

from fastapi import Request
from fastapi.responses import Response
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from tutti.access import GroupContext
from tutti.attachment_files import AttachmentFileError, prepare_file
from tutti.clock import today
from tutti.config import Settings
from tutti.date_limits import check_days
from tutti.error_codes import coded, passed_on
from tutti.file_cleanup import delete_after_commit, delete_after_rollback
from tutti.filestore import file_store
from tutti.groups.account_lock import stay_in_account
from tutti.history.service import record_event
from tutti.i18n import _, format_day, format_number, ngettext
from tutti.models import (
    AttachmentKind,
    ConsentKind,
    HonourBasis,
    HonourIssuer,
    HonourState,
    QuotaMetric,
    RegisterFunctionPeriod,
    RegisterHonour,
    RegisterHonourCondition,
    RegisterHonourOffice,
    RegisterPerson,
    RegisterPersonHonour,
    RegisterStatusPeriod,
    RegisterValue,
    StatusMeaning,
    ValueKind,
)
from tutti.modules.mitglieder.access import account_scope
from tutti.modules.mitglieder.active_years import ActiveYears, yearly_day, years_of
from tutti.modules.mitglieder.consents import granted_ids
from tutti.modules.mitglieder.events import lock_people
from tutti.modules.mitglieder.history import PERSON_KIND
from tutti.modules.mitglieder.honour_settings import HonourSettings, honour_settings
from tutti.modules.mitglieder.register import LEFT, OUTSIDE, meaning_not_in, repeated_place
from tutti.quotas.usage import book, ensure_room
from tutti.table_file import to_csv
from tutti.topic_requests.kinds import TopicReference, TopicRequest, TopicTarget

# Longest name, occasion and remark, honours per club, and the highest number of years of a rule
MAX_NAME = 120
MAX_OCCASION = 200
MAX_REMARK = 255
MAX_HONOURS = 200
MAX_YEARS = 100
# Conditions of one honour, one of them is enough (#1441)
MAX_CONDITIONS = 5
# The statuses of somebody who supports the club, and the bases that are only for them (#1404)
SUPPORTING = (StatusMeaning.SUPPORTING, StatusMeaning.HONORARY)
SUPPORTER_BASES = (HonourBasis.SUPPORTING_YEARS, HonourBasis.TOTAL_YEARS)
# The bases that go by statuses, only they can leave out the time in another club (#1440)
STATUS_BASES = (
    HonourBasis.ACTIVE_YEARS,
    HonourBasis.MEMBER_YEARS,
    HonourBasis.CONDITIONS,
    *SUPPORTER_BASES,
)
# The bases without one number of years and without a limit after the end of the time
WITHOUT_YEARS = (HonourBasis.NONE, HonourBasis.CONDITIONS)
# Rules that count the time in chosen functions
OFFICE_BASES = (HonourBasis.FUNCTION_YEARS, HonourBasis.CONDITIONS)
# Years a planned honour may lie in
FIRST_YEAR = 1900
LAST_YEAR = 2200
# Largest certificate and the pairs of one selection
MAX_CERTIFICATE_BYTES = 10 * 1024 * 1024
MAX_SELECTION = 500
# The steps of an association and of a club offered by ``create_default_honours``: name, issuer,
# basis and years; neutral names, a club renames them to what its association calls them
DEFAULT_HONOURS = (
    ("Verbandsehrennadel Bronze", HonourIssuer.ASSOCIATION, HonourBasis.ACTIVE_YEARS, 10),
    ("Verbandsehrennadel Silber", HonourIssuer.ASSOCIATION, HonourBasis.ACTIVE_YEARS, 20),
    ("Verbandsehrennadel Gold", HonourIssuer.ASSOCIATION, HonourBasis.ACTIVE_YEARS, 30),
    ("Verbandsehrennadel Gold mit Diamant", HonourIssuer.ASSOCIATION, HonourBasis.ACTIVE_YEARS, 40),
    ("Verbandsehrennadel Platin", HonourIssuer.ASSOCIATION, HonourBasis.ACTIVE_YEARS, 50),
    ("Vereinsehrennadel 25 Jahre", HonourIssuer.CLUB, HonourBasis.MEMBER_YEARS, 25),
    ("Vereinsehrennadel 40 Jahre", HonourIssuer.CLUB, HonourBasis.MEMBER_YEARS, 40),
)


class RegisterHonourError(ValueError):
    """A change of the catalogue or of an honour that is refused; the message is for the user."""

    def __init__(
        self, message: str, status: int, field: str | None = None, *, api_code: str = ""
    ) -> None:
        """Stores the message and the HTTP status the API answers with.

        :param message: German text for the user, empty for a plain 404.
        :param status: ``404`` (unknown honour, entry or person), ``409`` (name taken, honour in
            use, held twice) or ``422`` (wrong input).
        :param field: Field of the request the message belongs to, in a list with its place;
            ``None`` when it is about none.
        :param api_code: Code for an app (``api/errors.py``), empty for the one of the status.
        """
        super().__init__(message)
        self.status = status
        self.field = field
        self.api_code = api_code


@dataclass(frozen=True)
class Condition:
    """One condition of an honour with the basis ``conditions`` (#1441).

    :param member_years: Years of membership it asks for.
    :param office_years: Years in the chosen functions it asks for, 0 for none.
    """

    member_years: int
    office_years: int = 0

    @property
    def text(self) -> str:
        """Writes the condition for people to read.

        :return: ``40 Mitgliedsjahre und 10 Amtsjahre``, without the second part when it is 0.
        """
        member = ngettext(
            "%(count)d Mitgliedsjahr", "%(count)d Mitgliedsjahre", self.member_years
        ) % {"count": self.member_years}
        if not self.office_years:
            return member
        office = ngettext("%(count)d Amtsjahr", "%(count)d Amtsjahre", self.office_years) % {
            "count": self.office_years
        }
        return _("%(member)s und %(office)s") % {"member": member, "office": office}


def conditions_of(honour: RegisterHonour) -> tuple[Condition, ...]:
    """Gives the conditions of an honour in their order.

    :param honour: The catalogue entry.
    :return: The conditions, empty for another basis.
    """
    return tuple(Condition(c.member_years, c.office_years) for c in honour.conditions)


def chosen_functions(honour: RegisterHonour) -> frozenset[uuid.UUID]:
    """Gives the functions whose time an honour counts.

    A ``function_years`` rule keeps a single function in ``function_value_id`` and several ones in
    ``offices`` (``_stored_choice``), so everything that counts or compares asks here.

    :param honour: A catalogue entry.
    :return: Ids of the functions; none for a ``function_years`` rule that counts every function.
    """
    chosen = {office.value_id for office in honour.offices}
    if honour.function_value_id is not None:
        chosen.add(honour.function_value_id)
    return frozenset(chosen)


@dataclass(frozen=True)
class HonourRow:
    """A catalogue entry with its use, as the setup page and the API list it.

    :param honour: The catalogue entry.
    :param usage: Number of people who hold it (planned or awarded).
    :param function_name: Name of the function of a ``function_years`` rule with exactly one, empty
        otherwise.
    :param offices: Id and name of the functions the rule counts (``chosen_functions``), by name.
    """

    honour: RegisterHonour
    usage: int
    function_name: str
    offices: tuple[tuple[uuid.UUID, str], ...] = ()

    @property
    def condition_texts(self) -> list[str]:
        """Writes the conditions of the honour for the setup page.

        :return: One text per condition, empty for another basis.
        """
        return [condition.text for condition in conditions_of(self.honour)]


@dataclass(frozen=True)
class HonourEntry:
    """An honour of a person with its catalogue entry."""

    entry: RegisterPersonHonour
    honour: RegisterHonour


@dataclass(frozen=True)
class DueEntry:
    """A person who reaches an honour in the year asked for, or has it planned for that year.

    :param person: The person.
    :param honour: The honour.
    :param total_days: Days the basis counts up to the day of reckoning.
    :param years: Full calendar years (``_reckoned``).
    :param since: First day the basis counts, ``None`` when nothing counts (a planned honour).
    :param joined: First day of any status that counts as membership, the "Eintritt".
    :param cutoff: The day of reckoning, 31 December of the year.
    :param incomplete: Whether a period of the basis has no start day (#722), so the person has more
        time than the numbers say.
    :param condition: The first condition the person meets, ``None`` for another basis or a planned
        honour whose conditions the person does not meet.
    :param office: The time in the functions of an honour with conditions, ``None`` when it chose
        none.
    :param counted: What the basis counted; ``total_days`` alone when left out.
    :param functions: Names of the functions the years come from, only for ``function_years``.
    """

    person: RegisterPerson
    honour: RegisterHonour
    total_days: int
    years: int
    since: date | None
    joined: date | None
    cutoff: date
    incomplete: bool
    condition: Condition | None = None
    office: ActiveYears | None = None
    counted: ActiveYears | None = None
    functions: tuple[str, ...] = ()

    @property
    def years_text(self) -> str:
        """Writes the counted time for people to read.

        :return: ``12,5`` (``12.5`` in English), with "mind." in front when a period without a
            start day is missing.
        """
        return _at_least(self.years_display, self.incomplete)

    @property
    def office_display(self) -> float | None:
        """Gives the years in the chosen functions with one decimal, like ``years_display``.

        :return: The years, ``None`` without chosen functions.
        """
        return None if self.office is None else _tenths(self.office, self.cutoff)

    @property
    def unknown_start(self) -> bool:
        """Tells whether any counted period has no start day, of the membership or of an office.

        :return: ``True`` when one of the numbers is too low.
        """
        return self.incomplete or (self.office is not None and self.office.incomplete)

    @property
    def counted_text(self) -> str:
        """Writes the counted time with its unit, for the list and the topic.

        :return: ``12,5 Jahre``, ``12,5 fördernde Jahre`` where the time since the "Eintritt" is
            another one, or ``41,0 Mitgliedsjahre, 12,3 Amtsjahre`` for an honour with conditions.
        """
        if self.honour.basis == HonourBasis.CONDITIONS:
            text = _("%(years)s Mitgliedsjahre") % {"years": self.years_text}
            if self.office is None or self.office_display is None:
                return text
            years = _at_least(self.office_display, self.office.incomplete)
            return f"{text}, {_('%(years)s Amtsjahre') % {'years': years}}"
        if self.honour.basis == HonourBasis.SUPPORTING_YEARS:
            return _("%(years)s fördernde Jahre") % {"years": self.years_text}
        return _("%(years)s Jahre") % {"years": self.years_text}

    @property
    def years_display(self) -> float:
        """Gives the counted time in years with one decimal, as the pages show it.

        The full calendar years plus the share of the next one, cut (not rounded) to one decimal,
        so the number never shows a year the person has not reached yet.

        :return: ``years`` and the tenths of the year that runs.
        """
        return _tenths(self.counted or ActiveYears(self.since, self.total_days), self.cutoff)


@dataclass(frozen=True)
class DueResult:
    """What falls due in a year.

    :param year: The year.
    :param cutoff: The day of reckoning, 31 December of the year.
    :param due: People reaching an honour that is neither awarded nor planned, by honour order and
        name.
    :param planned: Honours planned for the year, by honour order and name.
    :param settled: Ids of the planned entries of people who are honorary members by now and, as
        the club set it, get no further honours of the club (#1442); never the honorary membership
        itself.
    """

    year: int
    cutoff: date
    due: list[DueEntry]
    planned: list[HonourEntry]
    settled: frozenset[uuid.UUID] = frozenset()


@dataclass(frozen=True)
class Pair:
    """One selected ``(person, honour)`` of a selection."""

    person_id: uuid.UUID
    honour_id: uuid.UUID


def display_name(person: RegisterPerson) -> str:
    """Writes the name of a person the way the lists show it.

    :param person: The person.
    :return: ``first last`` without empty parts.
    """
    return " ".join(part for part in (person.first_name, person.last_name) if part)


def _year_span(cutoff: date, years: int) -> int:
    """Counts the days of ``years`` calendar years ending on the day of reckoning.

    :param cutoff: 31 December of the year asked for.
    :param years: Number of years, 0 or more.
    :return: Days from 31 December of ``cutoff.year - years`` to ``cutoff``; for a start before
        the year 1 a number no counted time reaches.
    """
    if cutoff.year - years < 1:
        return 366 * years
    return (cutoff - date(cutoff.year - years, 12, 31)).days


def full_years(total_days: int, cutoff: date) -> int:
    """Turns counted days into full calendar years at a day of reckoning.

    ``n`` years are full when the days make at least ``_year_span(cutoff, n)``: a membership from
    1 January 2017 has 3652 days on 31 December 2026, exactly the ten calendar years 2017 to 2026.

    :param total_days: Days the basis counts, the day of reckoning included.
    :param cutoff: 31 December of the year asked for.
    :return: The highest ``n`` reached, 0 for none.
    """
    years = max(total_days * 4 // 1461 - 1, 0)
    while _year_span(cutoff, years + 1) <= total_days:
        years += 1
    while years and _year_span(cutoff, years) > total_days:
        years -= 1
    return years


def _reckoned(counted: ActiveYears, cutoff: date) -> int:
    """Gives the full calendar years of a counted time.

    :param counted: The time, breaks taken out.
    :param cutoff: 31 December of the year asked for.
    :return: The years completed within the single periods and those their remaining days make up
        together. An office from 1997 to 2011 is 15 years, however the leap days lie since.
    """
    rest = counted.total_days if counted.rest_days is None else counted.rest_days
    return counted.whole_years + full_years(rest, cutoff)


def _tenths(counted: ActiveYears, cutoff: date) -> float:
    """Turns a counted time into years with one decimal, cut and never rounded up.

    :param counted: The time, breaks taken out.
    :param cutoff: 31 December of the year asked for.
    :return: The full calendar years and the tenths of the one that runs.
    """
    rest = counted.total_days if counted.rest_days is None else counted.rest_days
    years = full_years(rest, cutoff)
    done = _year_span(cutoff, years)
    step = _year_span(cutoff, years + 1) - done
    return counted.whole_years + years + (rest - done) * 10 // step / 10


def _at_least(years: float, incomplete: bool) -> str:
    """Writes a number of years, marked when the real one is higher.

    :param years: The years with one decimal.
    :param incomplete: Whether a period without a start day is missing.
    :return: ``12,5`` or ``mind. 12,5``.
    """
    text = format_number(years, 1)
    return _("mind. %(years)s") % {"years": text} if incomplete else text


# ---- catalogue ----------------------------------------------------------------------------


def usage_counts(db: Session, honour_ids: Iterable[uuid.UUID]) -> dict[uuid.UUID, int]:
    """Counts the people holding each honour.

    :param db: Database session.
    :param honour_ids: The honours.
    :return: Number of entries by honour id; unused honours are missing.
    """
    ids = list(honour_ids)
    if not ids:
        return {}
    rows = db.execute(
        select(RegisterPersonHonour.honour_id, func.count())
        .where(RegisterPersonHonour.honour_id.in_(ids))
        .group_by(RegisterPersonHonour.honour_id)
    )
    return {honour_id: count for honour_id, count in rows}


def list_honours(
    db: Session, account_id: uuid.UUID, *, include_archived: bool = True
) -> list[HonourRow]:
    """Lists the catalogue of a club in its order.

    :param db: Database session.
    :param account_id: The club.
    :param include_archived: ``False`` leaves out archived honours (what a selection offers).
    :return: Rows by position and name.
    """
    query = select(RegisterHonour).where(RegisterHonour.account_id == account_id)
    if not include_archived:
        query = query.where(RegisterHonour.archived.is_(False))
    honours = list(db.scalars(query.order_by(RegisterHonour.position, RegisterHonour.name)))
    used = usage_counts(db, [h.id for h in honours])
    function_ids = {value_id for h in honours for value_id in chosen_functions(h)}
    names = (
        dict(
            db.execute(
                select(RegisterValue.id, RegisterValue.name).where(
                    RegisterValue.id.in_(function_ids)
                )
            ).all()
        )
        if function_ids
        else {}
    )
    return [
        HonourRow(
            h,
            used.get(h.id, 0),
            names.get(h.function_value_id, ""),
            tuple(
                sorted(
                    ((value_id, names[value_id]) for value_id in chosen_functions(h)),
                    key=lambda office: office[1].casefold(),
                )
            ),
        )
        for h in honours
    ]


def find_honour(db: Session, account_id: uuid.UUID, honour_id: uuid.UUID) -> RegisterHonour:
    """Loads an honour of the club.

    :param db: Database session.
    :param account_id: The club.
    :param honour_id: Id of the honour.
    :return: The honour.
    :raises RegisterHonourError: 404 for an unknown honour or one of another club.
    """
    honour = db.get(RegisterHonour, honour_id)
    if honour is None or honour.account_id != account_id:
        raise RegisterHonourError("", 404)
    return honour


def _clean_name(db: Session, account_id: uuid.UUID, name: str, exclude: uuid.UUID | None) -> str:
    """Trims an honour name and checks that no other honour of the club has it.

    :param db: Database session.
    :param account_id: The club.
    :param name: The wanted name.
    :param exclude: The honour being renamed.
    :return: The trimmed name.
    :raises RegisterHonourError: 422 for an empty or long name, 409 for a taken one.
    """
    cleaned = name.strip()
    if not cleaned or len(cleaned) > MAX_NAME:
        raise RegisterHonourError(
            _("Der Name muss 1 bis %(max)d Zeichen haben.") % {"max": MAX_NAME}, 422, "name"
        )
    query = select(RegisterHonour.id).where(
        RegisterHonour.account_id == account_id, func.lower(RegisterHonour.name) == cleaned.lower()
    )
    if exclude is not None:
        query = query.where(RegisterHonour.id != exclude)
    if db.scalar(query.limit(1)) is not None:
        raise RegisterHonourError(
            _("Diese Ehrung gibt es schon."), 409, "name", api_code="already_exists"
        )
    return cleaned


def _check_rule(
    db: Session,
    account_id: uuid.UUID,
    basis: HonourBasis,
    years: int | None,
    function_value_id: uuid.UUID | None,
    min_active_years: int,
    max_years_after_end: int | None,
    own_club_only: bool,
    conditions: Sequence[Condition],
    office_value_ids: Sequence[uuid.UUID],
) -> None:
    """Checks the rule of an honour: every part only with the basis it belongs to.

    :param db: Database session.
    :param account_id: The club.
    :param basis: What the years count.
    :param years: The years, ``None`` without a rule.
    :param function_value_id: The only function of a ``function_years`` rule.
    :param min_active_years: Active years a ``total_years`` rule asks for, 0 for none.
    :param max_years_after_end: Limit after the end of the counted time, ``None`` for none.
    :param own_club_only: Whether the time in another club is left out.
    :param conditions: The conditions of a ``conditions`` rule.
    :param office_value_ids: The functions whose years count, for a ``function_years`` rule or for
        the years in office of the conditions.
    :raises RegisterHonourError: 422 for years without a rule or a rule without years, a number
        out of range, a function that is no function of the club, or a part of the rule that goes
        with another basis.
    """
    if basis == HonourBasis.NONE:
        if years is not None:
            raise RegisterHonourError(_("Ohne Regel gibt es keine Jahre."), 422, "years")
    elif basis == HonourBasis.CONDITIONS:
        if years is not None:
            raise RegisterHonourError(
                _("Die Jahre stehen bei den einzelnen Voraussetzungen."), 422, "years"
            )
    elif years is None or not 1 <= years <= MAX_YEARS:
        raise RegisterHonourError(
            _("Die Jahre müssen zwischen 1 und %(max)d liegen.") % {"max": MAX_YEARS},
            422,
            "years",
        )
    if not 0 <= min_active_years <= MAX_YEARS:
        raise RegisterHonourError(
            _("Die Mindestzahl aktiver Jahre muss zwischen 0 und %(max)d liegen.")
            % {"max": MAX_YEARS},
            422,
            "min_active_years",
        )
    if min_active_years and basis != HonourBasis.TOTAL_YEARS:
        raise RegisterHonourError(
            _("Eine Mindestzahl aktiver Jahre gibt es nur bei der Gesamtmitgliedschaft."),
            422,
            "min_active_years",
        )
    if max_years_after_end is not None:
        if basis == HonourBasis.NONE:
            raise RegisterHonourError(
                _("Ohne Regel gibt es keine Frist."), 422, "max_years_after_end"
            )
        if basis == HonourBasis.CONDITIONS:
            raise RegisterHonourError(
                _("Bei mehreren Voraussetzungen gibt es keine Frist."), 422, "max_years_after_end"
            )
        if not 1 <= max_years_after_end <= MAX_YEARS:
            raise RegisterHonourError(
                _("Die Frist muss zwischen 1 und %(max)d Jahren liegen.") % {"max": MAX_YEARS},
                422,
                "max_years_after_end",
            )
    if own_club_only and basis not in STATUS_BASES:
        raise RegisterHonourError(
            _("„Nur Zeit im eigenen Verein“ geht nur bei aktiven, fördernden und Mitgliedsjahren."),
            422,
            "own_club_only",
        )
    _check_conditions(basis, conditions)
    _check_offices(db, account_id, basis, office_value_ids)
    if not office_value_ids and any(condition.office_years for condition in conditions):
        raise RegisterHonourError(
            _("Wähle aus, welche Funktionen als Amtsjahre zählen."), 422, "office_value_ids"
        )
    if function_value_id is None:
        return
    if basis != HonourBasis.FUNCTION_YEARS:
        raise RegisterHonourError(
            _("Eine Funktion gibt es nur bei Funktionsjahren."), 422, "function_value_id"
        )
    value = db.get(RegisterValue, function_value_id)
    if value is None or value.account_id != account_id or value.kind != ValueKind.FUNCTION:
        raise RegisterHonourError(_("Diese Funktion gibt es nicht."), 422, "function_value_id")
    if office_value_ids and set(office_value_ids) != {function_value_id}:
        raise RegisterHonourError(
            _("Die einzelne Funktion passt nicht zur Auswahl der Funktionen."),
            422,
            "function_value_id",
        )


def _check_conditions(basis: HonourBasis, conditions: Sequence[Condition]) -> None:
    """Checks the conditions of an honour (#1441).

    :param basis: What the years count.
    :param conditions: The conditions.
    :raises RegisterHonourError: 422 for conditions with another basis, none or too many of them
        and a number out of range.
    """
    if basis != HonourBasis.CONDITIONS:
        if conditions:
            raise RegisterHonourError(
                _("Das gibt es nur bei „Eine von mehreren Voraussetzungen“."), 422, "conditions"
            )
        return
    if not 1 <= len(conditions) <= MAX_CONDITIONS:
        raise RegisterHonourError(
            _("Trage 1 bis %(max)d Voraussetzungen ein.") % {"max": MAX_CONDITIONS},
            422,
            "conditions",
        )
    for place, condition in enumerate(conditions):
        if not 1 <= condition.member_years <= MAX_YEARS:
            raise RegisterHonourError(
                _("Die Mitgliedsjahre müssen zwischen 1 und %(max)d liegen.") % {"max": MAX_YEARS},
                422,
                f"conditions.{place}.member_years",
            )
        if not 0 <= condition.office_years <= MAX_YEARS:
            raise RegisterHonourError(
                _("Die Amtsjahre müssen zwischen 0 und %(max)d liegen.") % {"max": MAX_YEARS},
                422,
                f"conditions.{place}.office_years",
            )


def _check_offices(
    db: Session,
    account_id: uuid.UUID,
    basis: HonourBasis,
    office_value_ids: Sequence[uuid.UUID],
) -> None:
    """Checks the chosen functions of an honour (#1441, #1454).

    :param db: Database session.
    :param account_id: The club.
    :param basis: What the years count.
    :param office_value_ids: The chosen functions.
    :raises RegisterHonourError: 422 for functions with another basis and for a function that is
        none of the club or named twice.
    """
    if not office_value_ids:
        return
    if basis not in OFFICE_BASES:
        raise RegisterHonourError(
            _(
                "Funktionen gibt es nur bei Funktionsjahren und bei „Eine von mehreren "
                "Voraussetzungen“."
            ),
            422,
            "office_value_ids",
        )
    if (repeated := repeated_place(office_value_ids)) is not None:
        raise RegisterHonourError(
            _("Eine Funktion steht doppelt in der Auswahl."), 422, f"office_value_ids.{repeated}"
        )
    known = set(
        db.scalars(
            select(RegisterValue.id).where(
                RegisterValue.account_id == account_id,
                RegisterValue.kind == ValueKind.FUNCTION,
                RegisterValue.id.in_(office_value_ids),
            )
        )
    )
    for place, value_id in enumerate(office_value_ids):
        if value_id not in known:
            raise RegisterHonourError(
                _("Diese Funktion gibt es nicht."), 422, f"office_value_ids.{place}"
            )


def _stored_choice(
    basis: HonourBasis,
    function_value_id: uuid.UUID | None,
    office_value_ids: Sequence[uuid.UUID],
) -> tuple[uuid.UUID | None, Sequence[uuid.UUID]]:
    """Brings the checked choice of functions into the form it is stored in.

    A ``function_years`` rule with one function has it in ``function_value_id``, as before several
    could be chosen (#1454). So the rules and exports from before mean the same, and a client that
    only knows this field reads and writes them as ever.

    :param basis: What the years count.
    :param function_value_id: The only function.
    :param office_value_ids: The chosen functions.
    :return: The function for ``function_value_id`` and the ones for ``offices``.
    """
    if basis != HonourBasis.FUNCTION_YEARS:
        return function_value_id, office_value_ids
    if function_value_id is not None:
        return function_value_id, ()
    if len(office_value_ids) == 1:
        return office_value_ids[0], ()
    return None, office_value_ids


def _set_conditions(
    honour: RegisterHonour,
    conditions: Sequence[Condition],
    office_value_ids: Sequence[uuid.UUID],
) -> None:
    """Stores the checked conditions and functions of an honour in place of the old ones.

    :param honour: The honour; the caller flushes.
    :param conditions: The conditions in their order.
    :param office_value_ids: The functions for ``offices`` (``_stored_choice``).
    """
    if conditions_of(honour) != tuple(conditions):
        honour.conditions = [
            RegisterHonourCondition(
                account_id=honour.account_id,
                position=position,
                member_years=condition.member_years,
                office_years=condition.office_years,
            )
            for position, condition in enumerate(conditions)
        ]
    stored = {office.value_id: office for office in honour.offices}
    honour.offices = [
        stored.get(value_id)
        or RegisterHonourOffice(account_id=honour.account_id, value_id=value_id)
        for value_id in office_value_ids
    ]


def create_honour(
    db: Session,
    account_id: uuid.UUID,
    name: str,
    *,
    issuer: HonourIssuer = HonourIssuer.CLUB,
    basis: HonourBasis = HonourBasis.NONE,
    years: int | None = None,
    function_value_id: uuid.UUID | None = None,
    min_active_years: int = 0,
    max_years_after_end: int | None = None,
    own_club_only: bool = False,
    conditions: Sequence[Condition] = (),
    office_value_ids: Sequence[uuid.UUID] = (),
    grants_honorary: bool = False,
) -> RegisterHonour:
    """Adds an honour at the end of the catalogue.

    :param db: Database session; flushed, not committed.
    :param account_id: The club.
    :param name: Name, unique in the club ignoring case.
    :param issuer: Who awards it.
    :param basis: What the years count.
    :param years: Years to reach, required with a basis and forbidden without.
    :param function_value_id: The only function of a ``function_years`` rule. Any function counts
        when neither it nor ``office_value_ids`` is given.
    :param min_active_years: Active years a ``total_years`` rule asks for.
    :param max_years_after_end: How many years the end of the counted time may lie back, no limit
        when empty.
    :param own_club_only: Leave out the statuses that stand for another club.
    :param conditions: Conditions of a ``conditions`` rule, one of them is enough.
    :param office_value_ids: Functions whose years count for the conditions or together for a
        ``function_years`` rule.
    :param grants_honorary: The honour is the honorary membership.
    :return: The new honour.
    :raises RegisterHonourError: 422 for bad input or more than ``MAX_HONOURS`` honours, 409 for a
        taken name.
    """
    cleaned = _clean_name(db, account_id, name, None)
    _check_rule(
        db,
        account_id,
        basis,
        years,
        function_value_id,
        min_active_years,
        max_years_after_end,
        own_club_only,
        conditions,
        office_value_ids,
    )
    function_value_id, office_value_ids = _stored_choice(basis, function_value_id, office_value_ids)
    count = db.scalar(
        select(func.count())
        .select_from(RegisterHonour)
        .where(RegisterHonour.account_id == account_id)
    )
    if (count or 0) >= MAX_HONOURS:
        raise coded(
            RegisterHonourError(
                _("Höchstens %(max)d Ehrungen im Katalog.") % {"max": MAX_HONOURS}, 422, "name"
            ),
            "limit_reached",
        )
    last = db.scalar(
        select(func.max(RegisterHonour.position)).where(RegisterHonour.account_id == account_id)
    )
    honour = RegisterHonour(
        account_id=account_id,
        name=cleaned,
        issuer=issuer,
        basis=basis,
        years=years,
        function_value_id=function_value_id,
        min_active_years=min_active_years,
        max_years_after_end=max_years_after_end,
        own_club_only=own_club_only,
        grants_honorary=grants_honorary,
        position=(last + 1) if last is not None else 0,
    )
    _set_conditions(honour, conditions, office_value_ids)
    try:
        with db.begin_nested():
            db.add(honour)
    except IntegrityError as error:
        raise RegisterHonourError(
            _("Diese Ehrung gibt es schon."), 409, "name", api_code="already_exists"
        ) from error
    return honour


def update_honour(
    db: Session, honour: RegisterHonour, changes: Mapping[str, Any]
) -> RegisterHonour:
    """Changes an honour of the catalogue; people who hold it keep it.

    :param db: Database session; flushed, not committed.
    :param honour: The honour.
    :param changes: Any of ``name``, ``issuer``, ``basis``, ``years``, ``function_value_id``,
        ``min_active_years``, ``max_years_after_end``, ``own_club_only``, ``conditions``,
        ``office_value_ids``, ``grants_honorary`` and ``archived``; keys left out stay. The rule is
        checked as a whole after the change. For ``function_years`` a new ``function_value_id``
        or new ``office_value_ids`` replaces the whole choice. An empty ``function_value_id`` alone
        takes away a single function but leaves a choice of several: there it was empty before.
    :return: The honour.
    :raises RegisterHonourError: 422 for bad input, 409 for a taken name.
    """
    if changes.get("name") is not None:
        honour.name = _clean_name(db, honour.account_id, changes["name"], honour.id)
    if changes.get("issuer") is not None:
        honour.issuer = HonourIssuer(changes["issuer"])
    if changes.get("archived") is not None:
        honour.archived = bool(changes["archived"])
    if changes.get("grants_honorary") is not None:
        honour.grants_honorary = bool(changes["grants_honorary"])
    basis = HonourBasis(changes["basis"]) if changes.get("basis") is not None else honour.basis
    years = changes.get("years", honour.years)
    function_id = changes.get("function_value_id", honour.function_value_id)
    least = changes.get("min_active_years", honour.min_active_years)
    limit = changes.get("max_years_after_end", honour.max_years_after_end)
    own = bool(changes.get("own_club_only", honour.own_club_only))
    conditions = changes.get("conditions", conditions_of(honour))
    offices = changes.get("office_value_ids", [office.value_id for office in honour.offices])
    # Switching to another basis drops the parts of the old rule that do not go with it
    if basis in WITHOUT_YEARS and "years" not in changes:
        years = None
    if basis in WITHOUT_YEARS and "max_years_after_end" not in changes:
        limit = None
    if basis != HonourBasis.CONDITIONS and "conditions" not in changes:
        conditions = ()
    if basis != honour.basis and "office_value_ids" not in changes:
        offices = ()
    if basis != HonourBasis.FUNCTION_YEARS and "function_value_id" not in changes:
        function_id = None
    # One of the two fields of the choice alone replaces the other one
    if basis == HonourBasis.FUNCTION_YEARS and (
        ("function_value_id" in changes) != ("office_value_ids" in changes)
    ):
        if "office_value_ids" in changes:
            function_id = None
        elif function_id is not None:
            offices = ()
    if basis != HonourBasis.TOTAL_YEARS and "min_active_years" not in changes:
        least = 0
    if basis not in STATUS_BASES and "own_club_only" not in changes:
        own = False
    _check_rule(
        db, honour.account_id, basis, years, function_id, least, limit, own, conditions, offices
    )
    function_id, offices = _stored_choice(basis, function_id, offices)
    honour.basis, honour.years, honour.function_value_id = basis, years, function_id
    honour.min_active_years, honour.max_years_after_end = least, limit
    honour.own_club_only = own
    _set_conditions(honour, conditions, offices)
    try:
        with db.begin_nested():
            db.flush()
    except IntegrityError as error:
        raise RegisterHonourError(
            _("Diese Ehrung gibt es schon."), 409, "name", api_code="already_exists"
        ) from error
    return honour


def delete_honour(db: Session, honour: RegisterHonour) -> None:
    """Deletes an honour nobody holds.

    The row is locked first: an honour entered for a person at the same time waits for the delete
    (or the delete for it), so the count below cannot miss it. Should the database still refuse,
    the answer is the same 409.

    :param db: Database session; flushed, not committed.
    :param honour: The honour.
    :raises RegisterHonourError: 409 while people hold it; archive it instead.
    """
    db.execute(select(RegisterHonour.id).where(RegisterHonour.id == honour.id).with_for_update())
    used = usage_counts(db, [honour.id]).get(honour.id, 0)
    in_use = RegisterHonourError(
        _(
            "„%(name)s“ wird noch %(count)d-mal verwendet und kann nicht gelöscht werden. "
            "Archiviere die Ehrung stattdessen."
        )
        % {"name": honour.name, "count": max(used, 1)},
        409,
        api_code="in_use",
    )
    if used:
        raise in_use
    try:
        with db.begin_nested():
            db.delete(honour)
    except IntegrityError as error:
        raise in_use from error


def reorder_honours(db: Session, account_id: uuid.UUID, ids: Sequence[uuid.UUID]) -> None:
    """Sets the order of the catalogue; honours not named follow in their old order.

    :param db: Database session; flushed, not committed.
    :param account_id: The club.
    :param ids: Honour ids in the new order.
    :raises RegisterHonourError: 404 for an id that is no honour of the club, 422 for one named
        twice.
    """
    current = [row.honour for row in list_honours(db, account_id)]
    known = {honour.id: honour for honour in current}
    if (place := repeated_place(ids)) is not None:
        raise RegisterHonourError(
            _("Eine Ehrung steht doppelt in der Reihenfolge."), 422, f"ids.{place}"
        )
    if any(each not in known for each in ids):
        raise RegisterHonourError("", 404)
    ordered = [known[each] for each in ids] + [h for h in current if h.id not in set(ids)]
    for position, honour in enumerate(ordered):
        honour.position = position
    db.flush()


def missing_default_honours(
    names: Iterable[str],
) -> list[tuple[str, HonourIssuer, HonourBasis, int]]:
    """Picks the usual steps a catalogue does not have yet, ignoring case.

    Also used by the dry run of the MCP tool, so it names what ``create_default_honours`` adds.

    :param names: Names in the catalogue, archived honours included.
    :return: The missing entries of ``DEFAULT_HONOURS``, in order.
    """
    have = {name.lower() for name in names}
    return [step for step in DEFAULT_HONOURS if step[0].lower() not in have]


def create_default_honours(db: Session, account_id: uuid.UUID) -> list[RegisterHonour]:
    """Adds the usual steps of an association and a club to the catalogue.

    A name that exists already (ignoring case) is skipped, so calling this twice changes nothing.

    :param db: Database session; flushed, not committed.
    :param account_id: The club.
    :return: The honours that were created, in order.
    :raises RegisterHonourError: 422 when the catalogue would exceed ``MAX_HONOURS``.
    """
    names = db.scalars(select(RegisterHonour.name).where(RegisterHonour.account_id == account_id))
    return [
        create_honour(db, account_id, name, issuer=issuer, basis=basis, years=years)
        for name, issuer, basis, years in missing_default_honours(names)
    ]


# ---- honours of a person ------------------------------------------------------------------


def person_honours(db: Session, person: RegisterPerson) -> list[HonourEntry]:
    """Lists the honours of a person: awarded ones newest first, then the planned ones.

    :param db: Database session.
    :param person: The person.
    :return: Entries with their catalogue entry.
    """
    rows = db.execute(
        select(RegisterPersonHonour, RegisterHonour)
        .join(RegisterHonour, RegisterHonour.id == RegisterPersonHonour.honour_id)
        .where(RegisterPersonHonour.person_id == person.id)
    ).all()
    entries = [HonourEntry(entry, honour) for entry, honour in rows]
    entries.sort(
        key=lambda e: (
            e.entry.state != HonourState.AWARDED,
            -(e.entry.awarded_on or date.min).toordinal(),
            e.entry.year or 0,
            e.honour.position,
            e.honour.name,
        )
    )
    return entries


def find_entry(db: Session, person: RegisterPerson, entry_id: uuid.UUID) -> HonourEntry:
    """Loads an honour of a person.

    :param db: Database session.
    :param person: The person.
    :param entry_id: Id of the entry.
    :return: The entry with its catalogue entry.
    :raises RegisterHonourError: 404 for an unknown entry or one of another person.
    """
    entry = db.get(RegisterPersonHonour, entry_id)
    if entry is None or entry.person_id != person.id:
        raise RegisterHonourError("", 404)
    return HonourEntry(entry, db.get(RegisterHonour, entry.honour_id))  # type: ignore[arg-type]


def _check_text(value: str | None, limit: int, field: str) -> str:
    """Trims a free text and checks its length.

    :param value: The text, ``None`` for empty.
    :param limit: Longest length.
    :param field: Form field for the message.
    :return: The trimmed text.
    :raises RegisterHonourError: 422 for a text that is too long.
    """
    text = (value or "").strip()
    if len(text) > limit:
        raise RegisterHonourError(_("Höchstens %(max)d Zeichen.") % {"max": limit}, 422, field)
    return text


def _field_error(message: str, field: str) -> RegisterHonourError:
    """Builds the refusal of a wrong input that names its field.

    :param message: German text for the user.
    :param field: Name of the field.
    :return: The error, 422.
    """
    return RegisterHonourError(message, 422, field)


def _check_dates(
    state: HonourState,
    year: int | None,
    awarded_on: date | None,
    entry: RegisterPersonHonour | None = None,
) -> None:
    """Checks the day of an entry against its state.

    :param state: ``planned`` needs a year, ``awarded`` a day that is not in the future.
    :param year: Year of the ceremony.
    :param awarded_on: Day of the award.
    :param entry: The entry being changed, ``None`` for a new one.
    :raises RegisterHonourError: 422 when the date that goes with the state is missing or odd.
    """
    kept = {entry.year if entry else None}
    if state == HonourState.AWARDED and awarded_on is not None:
        # The year of an old award is the one of its day, checked below
        kept.add(awarded_on.year)
    if year is not None and not FIRST_YEAR <= year <= LAST_YEAR and year not in kept:
        raise RegisterHonourError(_("Das Jahr ist nicht möglich."), 422, "year")
    if state == HonourState.PLANNED:
        if year is None:
            raise RegisterHonourError(_("Für eine vorgesehene Ehrung fehlt das Jahr."), 422, "year")
        return
    if awarded_on is None:
        raise RegisterHonourError(
            _("Für eine verliehene Ehrung fehlt das Datum."), 422, "awarded_on"
        )
    if awarded_on > today():
        raise RegisterHonourError(
            _("Eine Ehrung kann nicht in der Zukunft verliehen sein."), 422, "awarded_on"
        )
    # Historic: old honours are entered from the records of the club
    check_days(_field_error, entry, historic=True, awarded_on=awarded_on)


def _describe(honour: RegisterHonour, entry: RegisterPersonHonour) -> str:
    """Writes an entry for the history of the person.

    :param honour: The catalogue entry.
    :param entry: The entry.
    :return: The name with the state and its day.
    """
    if entry.state == HonourState.PLANNED:
        return f"{honour.name} ({_('vorgesehen')} {entry.year})"
    day = entry.awarded_on.strftime("%d.%m.%Y") if entry.awarded_on else ""
    return f"{honour.name} ({_('verliehen')} {day})"


def _log(
    db: Session,
    ctx: GroupContext,
    person: RegisterPerson,
    before: str | None,
    after: str | None,
) -> None:
    """Writes the change of an honour to the history of the person.

    :param db: Database session.
    :param ctx: Group context of the request.
    :param person: The person.
    :param before: Description before, ``None`` when new.
    :param after: Description after, ``None`` when gone.
    """
    if before == after:
        return
    record_event(
        db,
        group_id=ctx.group.id,
        kind=PERSON_KIND,
        object_id=person.id,
        event="updated",
        data={"honours": [before, after]},
    )


def add_entry(
    db: Session,
    ctx: GroupContext,
    person: RegisterPerson,
    honour: RegisterHonour,
    *,
    state: HonourState,
    year: int | None = None,
    awarded_on: date | None = None,
    occasion: str | None = None,
    remark: str | None = None,
) -> RegisterPersonHonour:
    """Enters an honour for a person, planned or awarded.

    :param db: Database session; flushed, not committed.
    :param ctx: Group context of the request.
    :param person: The person.
    :param honour: The catalogue entry; an archived one cannot be given.
    :param state: ``planned`` (needs ``year``) or ``awarded`` (needs ``awarded_on``).
    :param year: Year of the ceremony; for an awarded honour it defaults to the year of the day.
    :param awarded_on: Day of the award.
    :param occasion: Where it was or will be handed over.
    :param remark: Free remark.
    :return: The entry.
    :raises RegisterHonourError: 404 for an honour of another club, 409 when the person holds it
        already or it is archived, 422 for missing or odd input.
    """
    if honour.account_id != person.account_id:
        raise RegisterHonourError("", 404)
    if honour.archived:
        raise RegisterHonourError(
            _("Diese Ehrung ist archiviert."), 409, "honour_id", api_code="archived"
        )
    _check_dates(state, year, awarded_on)
    entry = RegisterPersonHonour(
        account_id=person.account_id,
        person_id=person.id,
        honour_id=honour.id,
        state=state,
        year=year if state == HonourState.PLANNED else (year or awarded_on.year),  # type: ignore[union-attr]
        awarded_on=awarded_on if state == HonourState.AWARDED else None,
        occasion=_check_text(occasion, MAX_OCCASION, "occasion"),
        remark=_check_text(remark, MAX_REMARK, "remark"),
        created_by_id=ctx.user.id,
    )
    try:
        with db.begin_nested():
            db.add(entry)
    except IntegrityError as error:
        raise RegisterHonourError(
            _("Die Person hat diese Ehrung schon."), 409, "honour_id", api_code="already_exists"
        ) from error
    _log(db, ctx, person, None, _describe(honour, entry))
    return entry


def update_entry(
    db: Session,
    ctx: GroupContext,
    person: RegisterPerson,
    found: HonourEntry,
    changes: Mapping[str, Any],
) -> RegisterPersonHonour:
    """Changes an honour of a person, also from planned to awarded and back.

    :param db: Database session; flushed, not committed.
    :param ctx: Group context of the request.
    :param person: The person.
    :param found: The entry with its catalogue entry.
    :param changes: Any of ``state``, ``year``, ``awarded_on``, ``occasion`` and ``remark``; keys
        left out stay. An awarded entry that becomes planned loses its day and keeps its year.
    :return: The entry.
    :raises RegisterHonourError: 422 for missing or odd input.
    """
    entry, honour = found.entry, found.honour
    before = _describe(honour, entry)
    state = HonourState(changes["state"]) if changes.get("state") is not None else entry.state
    year = changes.get("year", entry.year)
    awarded_on = changes.get("awarded_on", entry.awarded_on)
    if state == HonourState.PLANNED:
        awarded_on = None
    elif year is None and awarded_on is not None:
        year = awarded_on.year
    _check_dates(state, year, awarded_on, entry)
    if "occasion" in changes:
        entry.occasion = _check_text(changes["occasion"], MAX_OCCASION, "occasion")
    if "remark" in changes:
        entry.remark = _check_text(changes["remark"], MAX_REMARK, "remark")
    entry.state, entry.year, entry.awarded_on = state, year, awarded_on
    db.flush()
    _log(db, ctx, person, before, _describe(honour, entry))
    return entry


def delete_entry(
    db: Session,
    settings: Settings,
    ctx: GroupContext,
    person: RegisterPerson,
    found: HonourEntry,
) -> None:
    """Removes an honour of a person with its certificate.

    :param db: Database session; flushed, not committed.
    :param settings: Settings naming the file store.
    :param ctx: Group context of the request.
    :param person: The person.
    :param found: The entry with its catalogue entry.
    """
    entry = found.entry
    _log(db, ctx, person, _describe(found.honour, entry), None)
    drop_certificate_file(db, settings, entry, group_id=ctx.group.id)
    db.delete(entry)
    db.flush()


# ---- certificate --------------------------------------------------------------------------


def read_certificate_upload(stream: BinaryIO, limit: int = MAX_CERTIFICATE_BYTES) -> bytes:
    """Reads an uploaded certificate into memory, one byte more than the limit allows.

    :param stream: The ``file`` of an ``UploadFile``.
    :param limit: Largest accepted size.
    :return: The bytes; ``set_certificate`` refuses them when they are too many.
    """
    return stream.read(limit + 1)


def certificate_key(entry: RegisterPersonHonour, suffix: str) -> str:
    """Builds a fresh storage key for the certificate of an entry.

    :param entry: The entry.
    :param suffix: File suffix with a dot (``.pdf``, ``.jpg``).
    :return: Key ``accounts/<account>/register/<person>/honours/<entry>-<token><suffix>``.
    """
    return (
        f"accounts/{entry.account_id}/register/{entry.person_id}/honours/"
        f"{entry.id}-{secrets.token_hex(6)}{suffix}"
    )


def set_certificate(
    db: Session,
    settings: Settings,
    ctx: GroupContext,
    found: HonourEntry,
    content: bytes,
    filename: str | None,
) -> None:
    """Checks a certificate and stores it, replacing the previous one.

    The file is judged by its content: a PDF or a picture (JPEG, PNG, WebP, HEIC), pictures are
    turned upright and written again without metadata.

    :param db: Database session; flushed, not committed.
    :param settings: Settings naming the file store and the quota.
    :param ctx: Group context of the request (its group owns the storage booking).
    :param found: The entry with its catalogue entry.
    :param content: The uploaded bytes.
    :param filename: Name of the upload, kept for the download.
    :raises RegisterHonourError: 422 for a file that is too large, empty or neither PDF nor
        picture.
    :raises QuotaExceededError: When the storage of the account is full.
    """
    entry = found.entry
    if len(content) > MAX_CERTIFICATE_BYTES:
        raise RegisterHonourError(
            _("Die Datei ist zu groß (höchstens %(size)d MB).")
            % {"size": MAX_CERTIFICATE_BYTES // (1024 * 1024)},
            422,
            "file",
        )
    try:
        prepared = prepare_file(content, AttachmentKind.DOCUMENT)
    except AttachmentFileError as error:
        raise passed_on(RegisterHonourError(str(error), 422, "file"), error) from error
    # Replacing a file by a smaller one needs no room, so a full storage never blocks that
    if not entry.certificate_key or len(prepared.content) > entry.certificate_size_bytes:
        ensure_room(db, settings, entry.account_id, QuotaMetric.STORAGE)
    store = file_store(settings)
    key = certificate_key(entry, prepared.suffix)
    delete_after_rollback(db, store, [key])
    store.write_bytes(key, prepared.content)
    old_key, old_size = entry.certificate_key, entry.certificate_size_bytes
    entry.certificate_key = key
    entry.certificate_type = prepared.content_type
    entry.certificate_name = (filename or "").strip()[
        :255
    ] or f"{found.honour.name}{prepared.suffix}"
    entry.certificate_size_bytes = len(prepared.content)
    book(
        db,
        entry.account_id,
        QuotaMetric.STORAGE,
        len(prepared.content) - old_size,
        group_id=ctx.group.id,
        ref=f"register-honour:{entry.id}",
    )
    if old_key:
        delete_after_commit(db, store, [old_key])
    db.flush()


def drop_certificate_file(
    db: Session,
    settings: Settings,
    entry: RegisterPersonHonour,
    *,
    group_id: uuid.UUID | None = None,
) -> bool:
    """Empties the certificate columns, gives the bytes back to the counter and drops the file.

    The file goes after the commit.

    :param db: Database session, the caller commits.
    :param settings: Settings naming the file store.
    :param entry: The entry.
    :param group_id: Group the booking belongs to, for the statistics.
    :return: ``True`` when there was a certificate.
    """
    key, size = entry.certificate_key, entry.certificate_size_bytes
    if not key:
        return False
    entry.certificate_key = None
    entry.certificate_name = ""
    entry.certificate_type = ""
    entry.certificate_size_bytes = 0
    book(
        db,
        entry.account_id,
        QuotaMetric.STORAGE,
        -size,
        group_id=group_id,
        ref=f"register-honour:{entry.id}",
    )
    delete_after_commit(db, file_store(settings), [key])
    return True


def drop_person_files(
    db: Session,
    settings: Settings,
    person: RegisterPerson,
    *,
    group_id: uuid.UUID | None = None,
) -> None:
    """Drops the certificates of all honours of a person; used when the person is deleted.

    :param db: Database session, the caller commits.
    :param settings: Settings naming the file store.
    :param person: The person.
    :param group_id: Group the booking belongs to, for the statistics.
    """
    for entry in db.scalars(
        select(RegisterPersonHonour).where(
            RegisterPersonHonour.person_id == person.id,
            RegisterPersonHonour.certificate_key.is_not(None),
        )
    ):
        drop_certificate_file(db, settings, entry, group_id=group_id)


def certificate_response(
    request: Request, settings: Settings, entry: RegisterPersonHonour
) -> Response:
    """Sends the certificate of an entry as a download.

    :param request: Current request.
    :param settings: Settings naming the file store.
    :param entry: The entry.
    :return: The file with its name.
    :raises FileNotFoundError: When the entry has no certificate or the file is gone.
    """
    if not entry.certificate_key:
        raise FileNotFoundError(str(entry.id))
    return file_store(settings).response(
        request,
        entry.certificate_key,
        entry.certificate_type or "application/octet-stream",
        {"Cache-Control": "private, no-cache"},
        filename=entry.certificate_name or None,
    )


# ---- falling due --------------------------------------------------------------------------


# First and last day of a period, either unknown or open
Period = tuple[date | None, date | None]


def _without(periods: Iterable[Period], taken: Sequence[Period]) -> list[Period]:
    """Cuts other periods out of some.

    :param periods: The periods; one without a start day stays whole, nobody knows its length.
    :param taken: What to cut out; without a start day everything up to its end.
    :return: What is left.
    """
    left: list[Period] = []
    for period in periods:
        pieces = [period]
        for first, last in taken:
            cut: list[Period] = []
            for start, end in pieces:
                if start is None or (first and end and end < first) or (last and last < start):
                    cut.append((start, end))
                    continue
                if first and start < first:
                    cut.append((start, first - timedelta(days=1)))
                if last and (end is None or end > last):
                    cut.append((last + timedelta(days=1), end))
            pieces = cut
        left += pieces
    return left


class _Status(NamedTuple):
    """A status period as the rules see it: its days and what its status says."""

    start: date | None
    end: date | None
    # The flag ``counts_for_honours`` of the period
    counts: bool
    meaning: StatusMeaning | None
    # The time was spent in another club (``RegisterValue.other_club``)
    other_club: bool


class _Office(NamedTuple):
    """A period in a function as the rules see it."""

    value_id: uuid.UUID
    name: str
    start: date | None
    end: date | None


class _Reached(NamedTuple):
    """What a person has towards an honour whose rule they meet."""

    counted: ActiveYears
    # The condition that is met and the time in the chosen functions (#1441)
    condition: Condition | None = None
    office: ActiveYears | None = None


class _Times:
    """The periods of one person that the rules count, loaded once for a whole account."""

    def __init__(self) -> None:
        """Starts without periods."""
        self.statuses: list[_Status] = []
        self.functions: list[_Office] = []

    def of(self, honour: RegisterHonour) -> "_Times":
        """Gives the periods that matter for an honour.

        :param honour: A catalogue entry.
        :return: All periods, or those without the time in another club when the honour is only for
            the own one. Whoever left or died did so for every club.
        """
        if not honour.own_club_only or not any(status.other_club for status in self.statuses):
            return self
        own = _Times()
        own.statuses = [s for s in self.statuses if not s.other_club or s.meaning in LEFT]
        own.functions = self.functions
        return own

    def _active(self) -> list[Period]:
        """Picks the active years of a rule that tells them from supporting ones.

        :return: The periods that count for the honours and are none of a supporting member.
        """
        return [
            (status.start, status.end)
            for status in self.statuses
            if status.counts and status.meaning not in LEFT + SUPPORTING
        ]

    def _supporting(self) -> list[Period]:
        """Picks the years as a supporting member, whether or not they count for the honours.

        :return: The supporting periods, and the honorary ones without the days the person was
            active.
        """
        by_meaning = {
            wanted: [(s.start, s.end) for s in self.statuses if s.meaning == wanted]
            for wanted in SUPPORTING
        }
        playing = [(s.start, s.end) for s in self.statuses if _plays(s.counts, s.meaning)]
        honorary = _without(by_meaning[StatusMeaning.HONORARY], playing)
        return by_meaning[StatusMeaning.SUPPORTING] + honorary

    def _basis(self, honour: RegisterHonour) -> list[Period]:
        """Picks the periods an honour counts, with or without a start day.

        :param honour: A catalogue entry; one without a rule shows the years of membership.
        :return: ``(start, end)`` pairs.
        """
        if honour.basis == HonourBasis.ACTIVE_YEARS:
            return [(s.start, s.end) for s in self.statuses if s.counts and s.meaning not in LEFT]
        if honour.basis in (HonourBasis.MEMBER_YEARS, *WITHOUT_YEARS):
            return [(s.start, s.end) for s in self.statuses if s.meaning not in OUTSIDE]
        if honour.basis == HonourBasis.SUPPORTING_YEARS:
            return self._supporting()
        if honour.basis == HonourBasis.TOTAL_YEARS:
            return self._active() + self._supporting()
        return [(office.start, office.end) for office in self._offices(honour)]

    def _offices(self, honour: RegisterHonour) -> list[_Office]:
        """Picks the periods in the functions of a ``function_years`` rule.

        :param honour: A catalogue entry.
        :return: The periods in the chosen functions, in every function without a choice.
        """
        chosen = chosen_functions(honour)
        return [office for office in self.functions if not chosen or office.value_id in chosen]

    def function_names(self, honour: RegisterHonour) -> tuple[str, ...]:
        """Names the functions the years of a ``function_years`` rule come from (#1454).

        :param honour: A catalogue entry.
        :return: Each name once, the function held first in front; none for another basis.
        """
        if honour.basis != HonourBasis.FUNCTION_YEARS:
            return ()
        held = sorted(self._offices(honour), key=lambda each: (each.start or date.min, each.name))
        return tuple(dict.fromkeys(office.name for office in held))

    def spans(self, honour: RegisterHonour) -> list[tuple[date, date | None]]:
        """Picks the periods an honour counts and whose length is known.

        :param honour: A catalogue entry; one without a rule shows the years of membership.
        :return: ``(start, end)`` pairs for ``years_of``. A period without a start day is left
            out: nobody knows how long it was (#722).
        """
        return [(start, end) for start, end in self._basis(honour) if start is not None]

    def incomplete(self, honour: RegisterHonour) -> bool:
        """Tells whether ``spans`` left out a period without a start day.

        :param honour: A catalogue entry.
        :return: ``True`` when the person has more time than ``spans`` adds up to.
        """
        return any(start is None for start, _end in self._basis(honour))

    def in_office(self, honour: RegisterHonour, cutoff: date) -> ActiveYears | None:
        """Counts the time in the functions chosen for the conditions of an honour.

        :param honour: A catalogue entry.
        :param cutoff: The day of reckoning.
        :return: The time, functions held at once counted once; ``None`` without chosen functions.
        """
        chosen = chosen_functions(honour)
        if honour.basis != HonourBasis.CONDITIONS or not chosen:
            return None
        periods = [(each.start, each.end) for each in self.functions if each.value_id in chosen]
        counted = years_of(((s, e) for s, e in periods if s is not None), cutoff)
        return replace(counted, incomplete=any(start is None for start, _end in periods))

    def met(self, honour: RegisterHonour, cutoff: date) -> _Reached:
        """Counts the time towards an honour and finds the condition it is enough for.

        :param honour: A catalogue entry.
        :param cutoff: The day of reckoning.
        :return: The counted time, with the first condition that is met and the years in office for
            an honour with conditions.
        """
        counted = years_of(self.spans(honour), cutoff)
        office = self.in_office(honour, cutoff)
        member = _reckoned(counted, cutoff)
        served = _reckoned(office, cutoff) if office else 0
        condition = next(
            (
                each
                for each in conditions_of(honour)
                if member >= each.member_years and served >= each.office_years
            ),
            None,
        )
        return _Reached(counted, condition, office)

    def belongs(self, cutoff: date) -> bool:
        """Tells whether the person is a member of the own club on the day.

        :param cutoff: The day.
        :return: ``True`` while a status that is a membership runs.
        """
        return any(
            s.meaning not in OUTSIDE
            and not s.other_club
            and (s.start is None or s.start <= cutoff)
            and (s.end is None or s.end >= cutoff)
            for s in self.statuses
        )

    def was_honorary(self) -> bool:
        """Tells whether the person ever had the status of an honorary member of the own club.

        :return: ``True`` also for one that ended: the club did that on purpose.
        """
        return any(s.meaning == StatusMeaning.HONORARY and not s.other_club for s in self.statuses)

    def in_club(self, year: int, cutoff: date) -> bool:
        """Tells whether the person is in the club on the day or left in that year.

        :param year: The year asked for.
        :param cutoff: 31 December of the year.
        :return: ``True`` when a status other than a leaving one runs on the day or ended in the
            year; ``False`` for a person who died by the day, whatever else is entered.
        """
        if any(
            s.meaning == StatusMeaning.DECEASED and (s.start is None or s.start <= cutoff)
            for s in self.statuses
        ):
            return False
        return any(
            s.meaning not in LEFT
            and not s.other_club
            and (s.start is None or s.start <= cutoff)
            and (s.end is None or s.end.year >= year)
            for s in self.statuses
        )

    def supports(self, year: int, cutoff: date) -> bool:
        """Tells whether the person supports the club on the day and is not active.

        :param year: The year asked for.
        :param cutoff: 31 December of the year.
        :return: ``True`` for a supporting or honorary member who is not active on that day; for
            somebody who left in the year their last day decides.
        """
        inside = [
            (min(s.end or cutoff, cutoff), s.counts, s.meaning)
            for s in self.statuses
            if s.meaning not in OUTSIDE and (s.start is None or s.start <= cutoff)
        ]
        last = max((end for end, _counts, _meaning in inside), default=None)
        if last is None or last.year < year:
            return False
        on_day = [(counts, meaning) for end, counts, meaning in inside if end == last]
        return any(meaning in SUPPORTING for _counts, meaning in on_day) and not any(
            _plays(counts, meaning) for counts, meaning in on_day
        )

    def _recent(self, honour: RegisterHonour, cutoff: date) -> bool:
        """Tells whether the counted time ended recently enough for an honour.

        :param honour: A catalogue entry.
        :param cutoff: The day of reckoning.
        :return: ``True`` without a limit, while the time runs, and until the day the limit of
            years after its last day is over.
        """
        limit = honour.max_years_after_end
        return limit is None or any(
            end is None or end >= cutoff or yearly_day(end, end.year + limit) >= cutoff
            for _start, end in self._basis(honour)
        )

    def reached(self, honour: RegisterHonour, year: int, cutoff: date) -> _Reached | None:
        """Counts the time towards an honour and checks its rule.

        :param honour: A catalogue entry with a rule.
        :param year: The year asked for.
        :param cutoff: 31 December of the year.
        :return: The counted time, ``None`` when the person does not reach the honour.
        """
        if not self.in_club(year, cutoff):
            return None
        if honour.basis in SUPPORTER_BASES and not self.supports(year, cutoff):
            return None
        # Nobody becomes an honorary member of a club they left, or a second time (#1441)
        if honour.grants_honorary and (not self.belongs(cutoff) or self.was_honorary()):
            return None
        met = self.met(honour, cutoff)
        if honour.basis == HonourBasis.CONDITIONS:
            return met if met.condition else None
        if _reckoned(met.counted, cutoff) < (honour.years or 0):
            return None
        if honour.min_active_years:
            active = years_of(((s, e) for s, e in self._active() if s is not None), cutoff)
            if _reckoned(active, cutoff) < honour.min_active_years:
                return None
        return met if self._recent(honour, cutoff) else None

    def joined(self) -> date | None:
        """Gives the first day of any status that is a membership in the own club.

        :return: The first start, ``None`` without one or when one of them has no start day.
        """
        starts = [s.start for s in self.statuses if s.meaning not in OUTSIDE and not s.other_club]
        known = [start for start in starts if start is not None]
        return min(known) if known and len(known) == len(starts) else None


def _plays(counts: bool, meaning: StatusMeaning | None) -> bool:
    """Tells whether a status makes somebody an active member.

    :param counts: Whether the period counts for the honours.
    :param meaning: What the status means, ``None`` for one the club named itself.
    :return: ``True`` for an active status, and for one of the club's own that counts.
    """
    return meaning == StatusMeaning.ACTIVE or (counts and meaning is None)


def _load_times(db: Session, account_id: uuid.UUID, cutoff: date) -> dict[uuid.UUID, _Times]:
    """Loads the status and function periods of all people of a club that start by a day.

    :param db: Database session.
    :param account_id: The club.
    :param cutoff: Periods that start later are left out.
    :return: The periods by person id, two queries however many people there are.
    """
    times: dict[uuid.UUID, _Times] = defaultdict(_Times)
    statuses = db.execute(
        select(
            RegisterStatusPeriod.person_id,
            RegisterStatusPeriod.valid_from,
            RegisterStatusPeriod.valid_to,
            RegisterStatusPeriod.counts_for_honours,
            RegisterValue.meaning,
            RegisterValue.other_club,
        )
        .join(RegisterPerson, RegisterPerson.id == RegisterStatusPeriod.person_id)
        .join(RegisterValue, RegisterValue.id == RegisterStatusPeriod.value_id)
        .where(
            RegisterPerson.account_id == account_id,
            RegisterStatusPeriod.valid_from.is_(None) | (RegisterStatusPeriod.valid_from <= cutoff),
        )
    )
    for person_id, *status in statuses:
        times[person_id].statuses.append(_Status(*status))
    functions = db.execute(
        select(
            RegisterFunctionPeriod.person_id,
            RegisterFunctionPeriod.value_id,
            RegisterValue.name,
            RegisterFunctionPeriod.valid_from,
            RegisterFunctionPeriod.valid_to,
        )
        .join(RegisterPerson, RegisterPerson.id == RegisterFunctionPeriod.person_id)
        .join(RegisterValue, RegisterValue.id == RegisterFunctionPeriod.value_id)
        .where(
            RegisterPerson.account_id == account_id,
            RegisterFunctionPeriod.valid_from.is_(None)
            | (RegisterFunctionPeriod.valid_from <= cutoff),
        )
    )
    for person_id, *office in functions:
        times[person_id].functions.append(_Office(*office))
    return times


def _held(
    db: Session, account_id: uuid.UUID
) -> tuple[dict[uuid.UUID, set[uuid.UUID]], dict[uuid.UUID, list[RegisterHonour]]]:
    """Loads which honours the people of a club hold or have planned.

    :param db: Database session.
    :param account_id: The club.
    :return: The honour ids held (any state, any year) by person id and the awarded honours by
        person id.
    """
    held: dict[uuid.UUID, set[uuid.UUID]] = defaultdict(set)
    awarded: dict[uuid.UUID, list[RegisterHonour]] = defaultdict(list)
    rows = db.execute(
        select(RegisterPersonHonour.person_id, RegisterPersonHonour.state, RegisterHonour)
        .join(RegisterHonour, RegisterHonour.id == RegisterPersonHonour.honour_id)
        .where(RegisterPersonHonour.account_id == account_id)
    )
    for person_id, state, honour in rows:
        held[person_id].add(honour.id)
        if state == HonourState.AWARDED:
            awarded[person_id].append(honour)
    return held, awarded


def honorary_people(db: Session, account_id: uuid.UUID, cutoff: date) -> set[uuid.UUID]:
    """Finds the honorary members of a club on a day, also those who only become one later.

    The committee has decided once the status is entered, however far its first day is away (#1442).

    :param db: Database session.
    :param account_id: The club.
    :param cutoff: The day. Whoever stopped being an honorary member before it is left out while
        another membership goes on; for somebody who left the club their last day in it decides.
    :return: Ids of the people. Honorary members of another club are none of this one.
    """
    ends: dict[uuid.UUID, list[tuple[date, bool]]] = defaultdict(list)
    for person_id, end, meaning in db.execute(
        select(RegisterStatusPeriod.person_id, RegisterStatusPeriod.valid_to, RegisterValue.meaning)
        .join(RegisterValue, RegisterValue.id == RegisterStatusPeriod.value_id)
        .where(
            RegisterValue.account_id == account_id,
            RegisterValue.other_club.is_(False),
            meaning_not_in(OUTSIDE),
        )
    ):
        ends[person_id].append((min(end or cutoff, cutoff), meaning == StatusMeaning.HONORARY))
    return {
        person_id
        for person_id, periods in ends.items()
        if (max(end for end, _honorary in periods), True) in periods
    }


def _superseded(
    honour: RegisterHonour, awarded: Iterable[RegisterHonour], active_covers: bool = False
) -> bool:
    """Tells whether a higher step of the same series was awarded.

    :param honour: The step in question.
    :param awarded: The honours the person got.
    :param active_covers: Whether an active honour stands for the supporting steps up to its years
        (``HonourSettings.active_covers_supporting``).
    :return: ``True`` for an awarded honour of the same issuer, basis and choice of functions with
        more years; for supporting years also for one of the whole membership with at least as many.
        The honorary membership is no step of a series, whatever its basis (#1441).
    """
    if honour.grants_honorary:
        return False
    years = honour.years or 0
    return any(
        other.issuer == honour.issuer
        and not other.grants_honorary
        and (
            (
                other.basis == honour.basis
                and chosen_functions(other) == chosen_functions(honour)
                and (other.years or 0) > years
            )
            or (
                honour.basis == HonourBasis.SUPPORTING_YEARS
                and other.basis == HonourBasis.TOTAL_YEARS
                and (other.years or 0) >= years
            )
            or (
                active_covers
                and honour.basis in SUPPORTER_BASES
                and other.basis == HonourBasis.ACTIVE_YEARS
                and (other.years or 0) >= years
            )
        )
        for other in awarded
    )


def _offered(
    reached: Sequence[RegisterHonour],
    held: Collection[uuid.UUID],
    awarded: Collection[RegisterHonour],
    active_covers: bool = False,
) -> set[uuid.UUID]:
    """Picks which of the honours a person reached are worth a line in the list.

    :param reached: The honours whose rule the person meets.
    :param held: Ids of the honours the person got or has planned.
    :param awarded: The honours the person got.
    :param active_covers: As in ``_superseded``.
    :return: Ids of those neither held nor superseded; of the two series for supporting members only
        the highest step, and one series per issuer.
    """
    series: dict[tuple[HonourIssuer, HonourBasis], list[RegisterHonour]] = defaultdict(list)
    for honour in reached:
        if honour.basis in SUPPORTER_BASES and not honour.grants_honorary:
            series[honour.issuer, honour.basis].append(honour)
    top = {
        key: [step for step in steps if step.years == max(each.years or 0 for each in steps)]
        for key, steps in series.items()
    }
    got = {honour.id for honour in awarded}
    wanted = [
        honour
        for honour in reached
        if honour.basis not in SUPPORTER_BASES or honour.grants_honorary
    ]
    for (issuer, basis), steps in top.items():
        # A step of the whole membership that is due or planned is the honour of the ceremony
        total = top.get((issuer, HonourBasis.TOTAL_YEARS), [])
        if basis == HonourBasis.TOTAL_YEARS or all(
            step.id in got or _superseded(step, awarded, active_covers) for step in total
        ):
            wanted += steps
    return {
        honour.id
        for honour in wanted
        if honour.id not in held and not _superseded(honour, awarded, active_covers)
    }


def _entry_order(entry: DueEntry) -> tuple[Any, ...]:
    """Gives the sort key of the lists: honour order, then the name of the person.

    :param entry: An entry.
    :return: The key.
    """
    return (
        entry.honour.position,
        entry.honour.name,
        entry.person.last_name.casefold(),
        entry.person.first_name.casefold(),
        entry.person.member_number,
    )


def _settles(honour: RegisterHonour, rules: HonourSettings) -> bool:
    """Tells whether honorary members are done with an honour.

    :param honour: The honour.
    :param rules: The settings of the club.
    :return: ``True`` for the honorary membership itself (#1441), and for the honours of the club
        when it set that (#1442).
    """
    return honour.grants_honorary or (
        rules.honorary_ends_club_honours and honour.issuer == HonourIssuer.CLUB
    )


def due_entries(db: Session, account_id: uuid.UUID, year: int) -> list[DueEntry]:
    """Finds the people who reach an honour in a year and neither hold nor have it planned.

    Whoever wants no further honours is left out, and honorary members for the honorary membership
    and, when the club set that, for its honours.

    :param db: Database session.
    :param account_id: The club.
    :param year: The year; the day of reckoning is its 31 December.
    :return: Entries by honour order, then person name.
    """
    cutoff = date(year, 12, 31)
    honours = [
        row.honour
        for row in list_honours(db, account_id, include_archived=False)
        if row.honour.years or row.honour.conditions
    ]
    if not honours:
        return []
    times = _load_times(db, account_id, cutoff)
    held, awarded = _held(db, account_id)
    rules = honour_settings(db, account_id)
    done = {honour.id for honour in honours if _settles(honour, rules)}
    honorary = honorary_people(db, account_id, cutoff) if done else set()
    unwilling = set(
        db.scalars(
            select(RegisterPerson.id).where(
                RegisterPerson.account_id == account_id, RegisterPerson.no_honours
            )
        )
    )
    found: list[tuple[RegisterHonour, uuid.UUID, _Reached]] = []
    for person_id, person_times in times.items():
        if person_id in unwilling:
            continue
        reached = [
            (honour, met)
            for honour in honours
            if not (person_id in honorary and honour.id in done)
            and (met := person_times.of(honour).reached(honour, year, cutoff)) is not None
        ]
        offered = _offered(
            [honour for honour, _met in reached],
            held.get(person_id, ()),
            awarded.get(person_id, ()),
            rules.active_covers_supporting,
        )
        found += [(honour, person_id, met) for honour, met in reached if honour.id in offered]
    people = {
        p.id: p
        for p in db.scalars(
            select(RegisterPerson).where(RegisterPerson.id.in_({item[1] for item in found}))
        )
    }
    entries = [
        _due_entry(people[person_id], honour, times[person_id], met, cutoff)
        for honour, person_id, met in found
    ]
    entries.sort(key=_entry_order)
    return entries


def _due_entry(
    person: RegisterPerson, honour: RegisterHonour, times: _Times, met: _Reached, cutoff: date
) -> DueEntry:
    """Builds a line of the lists of a year.

    :param person: The person.
    :param honour: The honour.
    :param times: All periods of the person.
    :param met: What ``_Times.met`` counted for the honour.
    :param cutoff: The day of reckoning.
    :return: The entry.
    """
    return DueEntry(
        person,
        honour,
        met.counted.total_days,
        _reckoned(met.counted, cutoff),
        met.counted.since,
        times.joined(),
        cutoff,
        times.of(honour).incomplete(honour),
        met.condition,
        met.office,
        met.counted,
        times.function_names(honour),
    )


def ceremony_entries(db: Session, account_id: uuid.UUID, year: int) -> list[DueEntry]:
    """Lists what the outputs of a year hold: the honours falling due and every planned one.

    The order list, the laudation sheet and the topic for the committee take this. A planned
    honour is listed whatever its rule says: also one without a rule (its years are the years of
    membership), an archived one and one the person does not reach. Its years and the day of
    joining are counted for the person like for a due one.

    :param db: Database session.
    :param account_id: The club.
    :param year: The year; the day of reckoning is its 31 December.
    :return: Entries by honour order, then person name.
    """
    cutoff = date(year, 12, 31)
    entries = due_entries(db, account_id, year)
    planned = planned_entries(db, account_id, year)
    if planned:
        times = _load_times(db, account_id, cutoff)
        people = {
            p.id: p
            for p in db.scalars(
                select(RegisterPerson).where(
                    RegisterPerson.id.in_({item.entry.person_id for item in planned})
                )
            )
        }
        for item in planned:
            person_times = times.get(item.entry.person_id) or _Times()
            met = person_times.of(item.honour).met(item.honour, cutoff)
            person = people[item.entry.person_id]
            entries.append(_due_entry(person, item.honour, person_times, met, cutoff))
        entries.sort(key=_entry_order)
    return entries


def planned_entries(db: Session, account_id: uuid.UUID, year: int) -> list[HonourEntry]:
    """Lists the honours planned for a year.

    :param db: Database session.
    :param account_id: The club.
    :param year: The year of the ceremony.
    :return: Entries by honour order, then person name.
    """
    rows = db.execute(
        select(RegisterPersonHonour, RegisterHonour, RegisterPerson)
        .join(RegisterHonour, RegisterHonour.id == RegisterPersonHonour.honour_id)
        .join(RegisterPerson, RegisterPerson.id == RegisterPersonHonour.person_id)
        .where(
            RegisterPersonHonour.account_id == account_id,
            RegisterPersonHonour.state == HonourState.PLANNED,
            RegisterPersonHonour.year == year,
        )
        .order_by(
            RegisterHonour.position,
            RegisterHonour.name,
            RegisterPerson.last_name,
            RegisterPerson.first_name,
            RegisterPerson.member_number,
        )
    ).all()
    return [HonourEntry(entry, honour) for entry, honour, _person in rows]


def due_honours(db: Session, account_id: uuid.UUID, year: int) -> DueResult:
    """Lists what falls due in a year and what is planned for it.

    :param db: Database session.
    :param account_id: The club.
    :param year: The year, 1900 to 2200.
    :return: The people reaching an honour and the honours planned for the year.
    :raises RegisterHonourError: 422 for a year out of range.
    """
    if not 1900 <= year <= 2200:
        raise RegisterHonourError(_("Das Jahr ist nicht möglich."), 422, "year")
    cutoff = date(year, 12, 31)
    planned = planned_entries(db, account_id, year)
    rules = honour_settings(db, account_id)
    settled = honorary_people(db, account_id, cutoff) if rules.honorary_ends_club_honours else set()
    return DueResult(
        year,
        cutoff,
        due_entries(db, account_id, year),
        planned,
        frozenset(
            item.entry.id
            for item in planned
            if item.entry.person_id in settled
            and item.honour.issuer == HonourIssuer.CLUB
            and not item.honour.grants_honorary
        ),
    )


def _check_selection(pairs: Sequence[Pair]) -> None:
    """Checks the size of a selection and that no pair is named twice.

    :param pairs: The selection.
    :raises RegisterHonourError: 422 for an empty, too large or doubled selection.
    """
    if not pairs:
        raise RegisterHonourError(_("Es ist nichts ausgewählt."), 422, "items")
    if len(pairs) > MAX_SELECTION:
        raise RegisterHonourError(
            _("Höchstens %(max)d Einträge auf einmal.") % {"max": MAX_SELECTION}, 422, "items"
        )
    if (place := repeated_place(pairs)) is not None:
        raise RegisterHonourError(
            _("Eine Auswahl steht doppelt in der Liste."), 422, f"items.{place}"
        )


@contextmanager
def _at_item(place: int) -> Iterator[None]:
    """Names the line of a selection whose honour ``add_entry`` refuses inside the block.

    :param place: Place of the pair in the selection.
    :raises RegisterHonourError: What the block raises; the day and the occasion are those of the
        whole request and keep their names.
    """
    try:
        yield
    except RegisterHonourError as error:
        if error.field == "honour_id":
            error.field = f"items.{place}.honour_id"
        raise


def _hold_people(db: Session, account_id: uuid.UUID, person_ids: Collection[uuid.UUID]) -> None:
    """Locks the people of a selection, by id, before the first honour is read or written (#1247).

    Two selections with the same people would otherwise wait for each other, each in the order it
    was sent in. What is planned or due is read afterwards.

    :param db: Database session, the locks hold until the commit.
    :param account_id: The club.
    :param person_ids: The people; ids of other clubs are left alone.
    """
    stay_in_account(db, account_id)
    of_club = select(RegisterPerson.id).where(
        RegisterPerson.account_id == account_id, RegisterPerson.id.in_(person_ids)
    )
    lock_people(db, db.scalars(of_club).all())


def _resolve(
    db: Session, account_id: uuid.UUID, pairs: Sequence[Pair]
) -> tuple[dict[uuid.UUID, RegisterPerson], dict[uuid.UUID, RegisterHonour]]:
    """Loads the people and honours of a selection, all of the club.

    :param db: Database session.
    :param account_id: The club.
    :param pairs: The selection.
    :return: People and honours by id.
    :raises RegisterHonourError: 404 for a person or honour that is no part of the club.
    """
    people = {
        p.id: p
        for p in db.scalars(
            select(RegisterPerson).where(
                RegisterPerson.account_id == account_id,
                RegisterPerson.id.in_({pair.person_id for pair in pairs}),
            )
        )
    }
    honours = {
        h.id: h
        for h in db.scalars(
            select(RegisterHonour).where(
                RegisterHonour.account_id == account_id,
                RegisterHonour.id.in_({pair.honour_id for pair in pairs}),
            )
        )
    }
    if any(pair.person_id not in people or pair.honour_id not in honours for pair in pairs):
        raise RegisterHonourError("", 404)
    return people, honours


def plan_honours(
    db: Session, ctx: GroupContext, account_id: uuid.UUID, year: int, pairs: Sequence[Pair]
) -> list[RegisterPersonHonour]:
    """Marks the selected people as planned for a ceremony.

    Every pair must fall due in the year; all are checked before the first is written.

    :param db: Database session; flushed, not committed.
    :param ctx: Group context of the request.
    :param account_id: The club.
    :param year: The year of the ceremony.
    :param pairs: The selected ``(person, honour)`` pairs.
    :return: The new entries.
    :raises RegisterHonourError: 404 for an unknown person or honour, 422 for a selection that is
        empty or too large or a year out of range, 409 for a pair that is not due in the year.
    """
    _check_selection(pairs)
    _hold_people(db, account_id, {pair.person_id for pair in pairs})
    due = {(e.person.id, e.honour.id) for e in due_honours(db, account_id, year).due}
    people, honours = _resolve(db, account_id, pairs)
    for place, pair in enumerate(pairs):
        if (pair.person_id, pair.honour_id) not in due:
            raise RegisterHonourError(
                _("%(person)s hat „%(honour)s“ im Jahr %(year)d nicht zu bekommen.")
                % {
                    "person": display_name(people[pair.person_id]),
                    "honour": honours[pair.honour_id].name,
                    "year": year,
                },
                409,
                f"items.{place}",
            )
    entries = []
    for place, pair in enumerate(pairs):
        with _at_item(place):
            entries.append(
                add_entry(
                    db,
                    ctx,
                    people[pair.person_id],
                    honours[pair.honour_id],
                    state=HonourState.PLANNED,
                    year=year,
                )
            )
    return entries


def award_honours(
    db: Session,
    ctx: GroupContext,
    account_id: uuid.UUID,
    year: int,
    pairs: Sequence[Pair],
    awarded_on: date,
    occasion: str | None = None,
) -> list[RegisterPersonHonour]:
    """Enters the selected honours as awarded in one step.

    A pair planned for this year turns into an awarded entry (an occasion noted when planning
    stays unless a new one is given), a pair that falls due in the year is created as awarded;
    every pair must be one of them, all are checked before the first is written. A pair planned
    for another year is refused: the list of that year awards it.

    :param db: Database session; flushed, not committed.
    :param ctx: Group context of the request.
    :param account_id: The club.
    :param year: The year the list was made for.
    :param pairs: The selected ``(person, honour)`` pairs.
    :param awarded_on: Day of the award, not in the future.
    :param occasion: Where it was handed over; empty keeps what planning noted.
    :return: The awarded entries.
    :raises RegisterHonourError: 404 for an unknown person or honour, 422 for a bad selection or
        day, 409 for a pair that is neither planned nor due.
    """
    _check_selection(pairs)
    _check_dates(HonourState.AWARDED, None, awarded_on)
    _hold_people(db, account_id, {pair.person_id for pair in pairs})
    due = {(e.person.id, e.honour.id) for e in due_honours(db, account_id, year).due}
    people, honours = _resolve(db, account_id, pairs)
    planned = {
        (entry.person_id, entry.honour_id): entry
        for entry in db.scalars(
            select(RegisterPersonHonour)
            .where(
                RegisterPersonHonour.account_id == account_id,
                RegisterPersonHonour.state == HonourState.PLANNED,
                RegisterPersonHonour.year == year,
                RegisterPersonHonour.person_id.in_(set(people)),
            )
            .execution_options(populate_existing=True)
        )
    }
    for place, pair in enumerate(pairs):
        key = (pair.person_id, pair.honour_id)
        if key not in planned and key not in due:
            raise RegisterHonourError(
                _("%(person)s hat „%(honour)s“ im Jahr %(year)d nicht zu bekommen.")
                % {
                    "person": display_name(people[pair.person_id]),
                    "honour": honours[pair.honour_id].name,
                    "year": year,
                },
                409,
                f"items.{place}",
            )
    done: list[RegisterPersonHonour] = []
    for place, pair in enumerate(pairs):
        person, honour = people[pair.person_id], honours[pair.honour_id]
        existing = planned.get((pair.person_id, pair.honour_id))
        if existing is not None:
            changes: dict[str, Any] = {"state": HonourState.AWARDED, "awarded_on": awarded_on}
            if occasion and occasion.strip():
                changes["occasion"] = occasion
            update_entry(db, ctx, person, HonourEntry(existing, honour), changes)
            done.append(existing)
        else:
            with _at_item(place):
                done.append(
                    add_entry(
                        db,
                        ctx,
                        person,
                        honour,
                        state=HonourState.AWARDED,
                        year=year,
                        awarded_on=awarded_on,
                        occasion=occasion,
                    )
                )
    return done


def unplan_honours(
    db: Session, ctx: GroupContext, account_id: uuid.UUID, entry_ids: Sequence[uuid.UUID]
) -> int:
    """Removes planned honours again.

    :param db: Database session; flushed, not committed.
    :param ctx: Group context of the request.
    :param account_id: The club.
    :param entry_ids: Ids of the planned entries.
    :return: How many were removed.
    :raises RegisterHonourError: 404 for an entry of another club, 409 for an entry already
        awarded (delete it on the sheet), 422 for an empty or doubled list.
    """
    if not entry_ids:
        raise RegisterHonourError(_("Es ist nichts ausgewählt."), 422, "entry_ids")
    if len(entry_ids) > MAX_SELECTION:
        raise RegisterHonourError(_("Die Auswahl ist nicht möglich."), 422, "entry_ids")
    if (place := repeated_place(entry_ids)) is not None:
        raise RegisterHonourError(_("Die Auswahl ist nicht möglich."), 422, f"entry_ids.{place}")
    asked = (
        RegisterPersonHonour.account_id == account_id,
        RegisterPersonHonour.id.in_(entry_ids),
    )
    holders = db.scalars(select(RegisterPersonHonour.person_id).where(*asked))
    _hold_people(db, account_id, set(holders))
    entries = list(
        db.scalars(
            select(RegisterPersonHonour).where(*asked).execution_options(populate_existing=True)
        )
    )
    if len(entries) != len(entry_ids):
        raise RegisterHonourError("", 404)
    awarded = {entry.id for entry in entries if entry.state != HonourState.PLANNED}
    for place, entry_id in enumerate(entry_ids):
        if entry_id in awarded:
            raise RegisterHonourError(
                _("Eine verliehene Ehrung lässt sich hier nicht entfernen."),
                409,
                f"entry_ids.{place}",
            )
    honours = {
        h.id: h
        for h in db.scalars(select(RegisterHonour).where(RegisterHonour.account_id == account_id))
    }
    people = {
        p.id: p
        for p in db.scalars(
            select(RegisterPerson).where(RegisterPerson.id.in_({e.person_id for e in entries}))
        )
    }
    for entry in entries:
        _log(db, ctx, people[entry.person_id], _describe(honours[entry.honour_id], entry), None)
        db.delete(entry)
    db.flush()
    return len(entries)


# ---- order list ---------------------------------------------------------------------------


def _due_note(entry: DueEntry) -> str:
    """Writes the note of a line of the order list.

    :param entry: The line.
    :return: The condition that is met, the years in office, the functions the years come from and
        whether a start is unknown, each only when there is something to say.
    """
    parts = []
    if entry.condition:
        parts.append(_("Voraussetzung: %(condition)s") % {"condition": entry.condition.text})
    if entry.office_display is not None:
        parts.append(_("%(years)s Amtsjahre") % {"years": format_number(entry.office_display, 1)})
    if entry.functions:
        parts.append(_("Funktionen: %(names)s") % {"names": ", ".join(entry.functions)})
    if entry.unknown_start:
        parts.append(_("Mindestens, ein Beginn ist unbekannt"))
    return "; ".join(parts)


def due_csv(db: Session, entries: Sequence[DueEntry]) -> bytes:
    """Writes the order list of the honours as CSV (semicolon, UTF-8).

    Columns: member number, name, date of birth, honour, issuer, years, joined and a note. The date
    of birth is written only for people who consented to "Geburtstag in Listen" (#715), like the
    member list shows it; otherwise the cell stays empty. The note says that the years are too low
    because the start of a period is not known (#722), and for an honour with conditions which one
    is met and the years in office (#1441), for years in functions which ones they were (#1454); the
    years themselves stay a number.

    :param db: Database session.
    :param entries: What ``ceremony_entries`` returned: due and planned honours of the year.
    :return: The file; cells a spreadsheet would run as a formula start with a quote.
    """
    birthdays = granted_ids(db, [e.person.id for e in entries], ConsentKind.BIRTHDAY)
    issuers = {
        HonourIssuer.ASSOCIATION: _("Verband"),
        HonourIssuer.CLUB: _("Verein"),
        HonourIssuer.DISTRICT: _("Kreis"),
    }
    headers = [
        _("Mitgliedsnummer"),
        _("Name"),
        _("Geburtsdatum"),
        _("Ehrung"),
        _("Herausgeber"),
        _("Jahre"),
        _("Eintritt"),
        _("Hinweis"),
    ]
    rows = [
        [
            entry.person.member_number,
            display_name(entry.person),
            entry.person.birth_date if entry.person.id in birthdays else None,
            entry.honour.name,
            issuers[entry.honour.issuer],
            f"{entry.years_display:.1f}".replace(".", ","),
            entry.joined,
            _due_note(entry),
        ]
        for entry in entries
    ]
    return to_csv(headers, rows)


# ---- helpers of the pages -----------------------------------------------------------------


def planned_entry_ids(
    db: Session, account_id: uuid.UUID, year: int, pairs: Sequence[Pair]
) -> list[uuid.UUID]:
    """Finds the planned entries of a year that belong to selected ``(person, honour)`` pairs.

    The page lists the planned honours as pairs like the due ones; ``unplan_honours`` wants the ids
    of the entries.

    :param db: Database session.
    :param account_id: The club.
    :param year: The year the entries are planned for.
    :param pairs: The selected pairs.
    :return: The entry ids in the order of the pairs.
    :raises RegisterHonourError: 422 for a bad selection, 409 for a pair that is not planned for
        the year.
    """
    _check_selection(pairs)
    found = {
        (entry.person_id, entry.honour_id): entry.id
        for entry in db.scalars(
            select(RegisterPersonHonour).where(
                RegisterPersonHonour.account_id == account_id,
                RegisterPersonHonour.state == HonourState.PLANNED,
                RegisterPersonHonour.year == year,
                RegisterPersonHonour.person_id.in_({pair.person_id for pair in pairs}),
            )
        )
    }
    ids = [found.get((pair.person_id, pair.honour_id)) for pair in pairs]
    if any(each is None for each in ids):
        raise RegisterHonourError(_("Diese Ehrung ist für das Jahr nicht vorgesehen."), 409)
    return [each for each in ids if each is not None]


def topic_markdown(entries: Sequence[DueEntry], *, with_joined: bool) -> str:
    """Writes the honours of a year as a Markdown list for a topic of the committee.

    The text holds the names, the honour and the counted years, and the day of joining and the
    functions the years come from only for a confidential topic: whoever reads the topics of the
    committee may not read the card index.

    :param entries: What ``ceremony_entries`` returned: due and planned honours of the year.
    :param with_joined: Add the day of joining and the functions (the topic is confidential).
    :return: One heading per honour with a bullet per person; a short note for an empty list.
    """
    if not entries:
        return _("Für dieses Jahr ist keine Ehrung fällig.")
    lines: list[str] = []
    current: uuid.UUID | None = None
    for entry in entries:
        if entry.honour.id != current:
            current = entry.honour.id
            if lines:
                lines.append("")
            lines.append(f"**{entry.honour.name}**")
            lines.append("")
        joined = (
            f", {_('Eintritt')} {format_day(entry.joined)}" if with_joined and entry.joined else ""
        )
        held = f"; {', '.join(entry.functions)}" if with_joined and entry.functions else ""
        met = (
            "; " + _("Voraussetzung: %(condition)s") % {"condition": entry.condition.text}
            if entry.condition
            else ""
        )
        lines.append(f"- {display_name(entry.person)} ({entry.counted_text}{held}{joined}{met})")
    return "\n".join(lines)


def submit_topic(
    db: Session, ctx: GroupContext, target: TopicTarget, year: int
) -> tuple[TopicReference, bool]:
    """Hands the honours of a year to the committee as a topic "Ehrungen <Jahr>".

    A member with the right for confidential items of the committee makes a confidential topic with
    the day of joining; anyone else an open one with names, honours and years only, so nothing
    more of the card index reaches the readers of the topics.

    :param db: Database session, the caller commits.
    :param ctx: Group context of the member handing the topic over.
    :param target: Who takes the topic (``topic_requests.service.topic_target``).
    :param year: The year of the honours.
    :return: Where the topic lives and whether it is confidential.
    :raises TopicTargetError: when the committee refuses a value.
    """
    confidential = ctx.can(target.confidential_permission)
    entries = ceremony_entries(db, account_scope(ctx), year)
    reference = target.accept(
        db,
        ctx,
        TopicRequest(
            title=_("Ehrungen %(year)d") % {"year": year},
            description=topic_markdown(entries, with_joined=confidential),
            membership_id=ctx.membership.id if ctx.is_member else None,
            confidential=confidential,
        ),
    )
    return reference, confidential
