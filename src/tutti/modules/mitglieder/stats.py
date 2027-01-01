# SPDX-License-Identifier: AGPL-3.0-or-later
"""Figures and the age chart of the member records for the start page and the statistics (#725).

The start page counts live (``overview_figures``): the members, the active ones, the joins and
leaves of the year and the average age. The statistics store the same counts every night
(``stat_snapshot``). One chart (``overview_charts``, #373) shows the age structure of the members.
Everything only counts: a figure never names a person, and an average age (of the club and per
area) is only shown where at least ``MIN_FOR_AVERAGE`` people have a birth date, so nobody can be
read from it.

"Member" here is a person with a running status that is none of "Extern", "Gast", "Aushilfe",
"Ausgetreten" or "Verstorben" and does not stand for time in another club (#1440). A join is the
first such status starting in the year, a leave is a status "Ausgetreten" or "Verstorben" starting
in the year. The records belong to the club, so two groups of one club count the same people.
"""

import uuid
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from tutti.clock import today
from tutti.i18n import _, _l, ngettext
from tutti.models import (
    Group,
    RegisterAreaPeriod,
    RegisterPerson,
    RegisterStatusPeriod,
    RegisterValue,
    StatusMeaning,
)
from tutti.modules.mitglieder.people import age_on
from tutti.modules.mitglieder.register import LEFT, OUTSIDE, meaning_not_in, running_on
from tutti.stats.charts import ChartSeries, OverviewChart
from tutti.stats.figures import OverviewFigure, StatFigure

# Smallest number of people with a birth date for which an average age is shown
MIN_FOR_AVERAGE = 3
# Upper limit (exclusive) of each age band of the chart; the last band is open
AGE_BANDS = (10, 20, 30, 40, 50, 60, 70)

STAT_FIGURES: tuple[StatFigure, ...] = (
    StatFigure("mitglieder.members", _l("Mitglieder")),
    StatFigure("mitglieder.active", _l("Aktive Mitglieder")),
    StatFigure("mitglieder.joined_year", _l("Zugänge im laufenden Jahr")),
    StatFigure("mitglieder.left_year", _l("Abgänge im laufenden Jahr")),
    StatFigure("mitglieder.average_age", _l("Durchschnittsalter der Mitglieder")),
)


@dataclass(frozen=True)
class AreaAge:
    """The members of one area with their average age, for the table of the start page.

    :param area: Name of the area.
    :param members: Members in the area today.
    :param average: Average age in years, ``None`` when fewer than ``MIN_FOR_AVERAGE`` of them
        have a birth date.
    """

    area: str
    members: int
    average: int | None


def member_birth_dates(
    db: Session, account_id: uuid.UUID, on: date
) -> dict[uuid.UUID, date | None]:
    """Loads the members of a club on a day with their birth date.

    :param db: Database session.
    :param account_id: The club.
    :param on: The day.
    :return: Birth date (``None`` when unknown) by person id, of everyone with a running status
        that is a membership.
    """
    rows = db.execute(
        select(RegisterPerson.id, RegisterPerson.birth_date)
        .join(RegisterStatusPeriod, RegisterStatusPeriod.person_id == RegisterPerson.id)
        .join(RegisterValue, RegisterValue.id == RegisterStatusPeriod.value_id)
        .where(
            RegisterPerson.account_id == account_id,
            running_on(RegisterStatusPeriod, on),
            meaning_not_in(OUTSIDE),
            RegisterValue.other_club.is_(False),
        )
        .distinct()
    ).all()
    return {person_id: born for person_id, born in rows}


def counts(db: Session, group: Group) -> dict[str, int]:
    """Counts the figures for one group, the same way for page and statistics.

    :param db: Database session.
    :param group: The group.
    :return: Values by key of ``STAT_FIGURES``.
    """
    account_id, now = group.account_id, today()
    members = member_birth_dates(db, account_id, now)
    active = db.scalar(
        select(func.count(func.distinct(RegisterStatusPeriod.person_id)))
        .join(RegisterPerson, RegisterPerson.id == RegisterStatusPeriod.person_id)
        .join(RegisterValue, RegisterValue.id == RegisterStatusPeriod.value_id)
        .where(
            RegisterPerson.account_id == account_id,
            running_on(RegisterStatusPeriod, now),
            RegisterValue.meaning == StatusMeaning.ACTIVE,
            RegisterValue.other_club.is_(False),
        )
    )
    first_day, last_day = date(now.year, 1, 1), date(now.year, 12, 31)
    joined = db.scalar(
        select(func.count()).select_from(
            select(RegisterStatusPeriod.person_id)
            .join(RegisterPerson, RegisterPerson.id == RegisterStatusPeriod.person_id)
            .join(RegisterValue, RegisterValue.id == RegisterStatusPeriod.value_id)
            .where(
                RegisterPerson.account_id == account_id,
                meaning_not_in(OUTSIDE),
                # The years elsewhere end before somebody joins this club (#1440)
                RegisterValue.other_club.is_(False),
            )
            .group_by(RegisterStatusPeriod.person_id)
            .having(
                func.min(RegisterStatusPeriod.valid_from).between(first_day, last_day),
                # A membership without a start day is an old one, not one of this year (#722)
                func.bool_and(RegisterStatusPeriod.valid_from.is_not(None)),
            )
            .subquery()
        )
    )
    left = db.scalar(
        select(func.count(func.distinct(RegisterStatusPeriod.person_id)))
        .join(RegisterPerson, RegisterPerson.id == RegisterStatusPeriod.person_id)
        .join(RegisterValue, RegisterValue.id == RegisterStatusPeriod.value_id)
        .where(
            RegisterPerson.account_id == account_id,
            RegisterValue.meaning.in_(LEFT),
            RegisterStatusPeriod.valid_from.between(first_day, last_day),
        )
    )
    ages = [age_on(born, now) for born in members.values() if born is not None]
    known = [age for age in ages if age is not None]
    return {
        "mitglieder.members": len(members),
        "mitglieder.active": active or 0,
        "mitglieder.joined_year": joined or 0,
        "mitglieder.left_year": left or 0,
        "mitglieder.average_age": (
            round(sum(known) / len(known)) if len(known) >= MIN_FOR_AVERAGE else 0
        ),
    }


def stat_snapshot(db: Session, group: Group) -> dict[str, int]:
    """Computes the snapshot figures of the module for one group, every night.

    :param db: Database session.
    :param group: The group.
    :return: Values by key, see ``counts``.
    """
    return counts(db, group)


def overview_figures(db: Session, group: Group) -> list[OverviewFigure]:
    """Counts the current figures for the start page of the module.

    All of them are for every reader of the records (``mitglieder.lesen``); they count people,
    never name one.

    :param db: Database session.
    :param group: The group.
    :return: The figures in display order.
    """
    values = counts(db, group)
    figures = [
        OverviewFigure(
            "mitglieder.members",
            _("Mitglieder"),
            values["mitglieder.members"],
            path="/register/people",
        ),
        OverviewFigure("mitglieder.active", _("davon aktiv"), values["mitglieder.active"]),
        OverviewFigure(
            "mitglieder.joined_year", _("Zugänge dieses Jahr"), values["mitglieder.joined_year"]
        ),
        OverviewFigure(
            "mitglieder.left_year", _("Abgänge dieses Jahr"), values["mitglieder.left_year"]
        ),
    ]
    # Without enough birth dates the average stays out of the page instead of showing a 0
    if values["mitglieder.average_age"]:
        figures.append(
            OverviewFigure(
                "mitglieder.average_age",
                _("Jahre im Durchschnitt"),
                values["mitglieder.average_age"],
            )
        )
    return figures


def age_band(age: int) -> int:
    """Gives the index of the age band of the chart an age belongs to.

    :param age: Age in years.
    :return: Index into the categories of ``age_labels``.
    """
    return next((index for index, limit in enumerate(AGE_BANDS) if age < limit), len(AGE_BANDS))


def age_labels() -> tuple[str, ...]:
    """Names the age bands of the chart.

    :return: One label per band, ``unter 10`` up to ``ab 70``.
    """
    labels = [_("unter {limit}").format(limit=AGE_BANDS[0])]
    for low, high in zip(AGE_BANDS, AGE_BANDS[1:], strict=False):
        labels.append(f"{low}–{high - 1}")
    labels.append(_("ab {limit}").format(limit=AGE_BANDS[-1]))
    return tuple(labels)


def age_chart(db: Session, group: Group) -> OverviewChart:
    """Draws the age structure of the members in bands of ten years.

    :param db: Database session.
    :param group: The group.
    :return: The chart, one series; the note says how many members have no birth date.
    """
    members = member_birth_dates(db, group.account_id, today())
    values = [0] * (len(AGE_BANDS) + 1)
    unknown = 0
    for born in members.values():
        age = age_on(born, today())
        if age is None:
            unknown += 1
        else:
            values[age_band(age)] += 1
    note = ""
    if unknown:
        note = ngettext(
            "{count} Mitglied ohne Geburtsdatum.", "{count} Mitglieder ohne Geburtsdatum.", unknown
        ).format(count=unknown)
    labels = age_labels()
    return OverviewChart(
        key="mitglieder.ages",
        title=_("Altersstruktur der Mitglieder"),
        categories=labels,
        details=labels,
        series=(ChartSeries(_("Mitglieder"), tuple(values)),),
        note=note,
    )


def overview_charts(
    db: Session, group: Group, may: Callable[[str | None], bool]
) -> list[OverviewChart]:
    """Draws the charts of the module: the age structure.

    :param db: Database session.
    :param group: The group.
    :param may: Whether the member may see a permission; ``None`` stands for the read right.
    :return: The charts in display order, empty for a member without the read right.
    """
    if not may(None):
        return []
    return [age_chart(db, group)]


def area_ages(db: Session, account_id: uuid.UUID, on: date) -> list[AreaAge]:
    """Lists the members and their average age per area.

    :param db: Database session.
    :param account_id: The club.
    :param on: The day.
    :return: One row per area with members, in the order of the value list; the average only
        where ``MIN_FOR_AVERAGE`` people have a birth date.
    """
    members = member_birth_dates(db, account_id, on)
    rows = db.execute(
        select(RegisterAreaPeriod.person_id, RegisterValue.name)
        .join(RegisterValue, RegisterValue.id == RegisterAreaPeriod.value_id)
        .where(
            RegisterValue.account_id == account_id,
            running_on(RegisterAreaPeriod, on),
            RegisterAreaPeriod.person_id.in_(list(members)),
        )
        .order_by(RegisterValue.position, RegisterValue.name)
    ).all()
    by_area: dict[str, list[date | None]] = defaultdict(list)
    for person_id, name in rows:
        by_area[name].append(members[person_id])
    result = []
    for name, births in by_area.items():
        ages = [age for born in births if (age := age_on(born, on)) is not None]
        average = round(sum(ages) / len(ages)) if len(ages) >= MIN_FOR_AVERAGE else None
        result.append(AreaAge(name, len(births), average))
    return result
