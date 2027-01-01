# SPDX-License-Identifier: AGPL-3.0-or-later
"""Demo data of the cash registers (#698) and drinks (#1005) of a past event and the next festival.

"Dämmerschoppen am Probelokal" is over. Its entrance and its counter are counted, confirmed by two
members and closed: the counter took in food and drinks in one sum, split by the drinks used, and
paid for ice cubes out of the till. Its drinks came with two deliveries and are settled by
consumption. In Beispielstadt both registers wait in the bookkeeping as proposals with their sheet.
The cake stand is counted, but only one of two has confirmed it. The next summer festival has two
registers with their responsible members and the price list of the drinks, nothing counted yet.

The registers name accounts of the books, so this runs after ``seed_accounting``. The English group
gets the same without accounts, because Beispielstadt leads the books.
"""

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from tutti.access import GroupContext
from tutti.accounting_sources.service import booking_choices
from tutti.clock import today
from tutti.config import Settings
from tutti.models import (
    CashCountKind,
    DrinkContainer,
    Group,
    Membership,
    PlanningCashRegister,
    PlanningProject,
    ProjectKind,
    ProjectStatus,
    User,
)
from tutti.modules.organisation import cash, drinks
from tutti.modules.organisation.access import CASH, OWN, READ
from tutti.modules.organisation.service import Person, ProjectValues, create_project
from tutti.seed.change_log import acting_as
from tutti.seed.language import english
from tutti.seed.members import SUBJECT_PREFIX
from tutti.seed.organisation import _local, say
from tutti.seed.samples import photo_jpeg

# Texts in German and English, picked by the language of the group
TEXTS = {
    "event": ("Dämmerschoppen am Probelokal", "Open evening at the rehearsal hall"),
    "place": ("Beispielstadt, Probelokal", "Exampleton, rehearsal hall"),
    "entrance": ("Kasse Eintritt", "Entrance"),
    "tickets": ("Eintritt", "Tickets"),
    "counter": ("Kasse Theke", "Counter"),
    "food": ("Speisen", "Food"),
    "drinks": ("Getränke", "Drinks"),
    "cake": ("Kasse Kuchen", "Cake stand"),
    "cakes": ("Kuchenverkauf", "Cakes"),
    "basis": (
        "Getränke nach Verbrauch, der Rest sind Speisen",
        "Drinks by what was used, the rest is food",
    ),
    "ice": ("Eiswürfel nachgekauft", "Bought more ice cubes"),
    "receipt": ("Kassenbon", "Till receipt"),
    "skim": ("Scheine in den Tresor gebracht", "Notes taken to the safe"),
    "bar": ("Kasse Getränke", "Drinks"),
    "kitchen": ("Kasse Essen", "Food"),
    "supplier": ("Getränkehandel, Lieferschein 1041", "Drinks supplier, delivery note 1041"),
    "again": ("Nachlieferung am Nachmittag", "Second delivery in the afternoon"),
}
# Drinks of both events: name in German and English, container, portions, price of a portion, price
# and deposit of a container
DRINKS = (
    ("Bier vom Fass 0,4 l", "Draught beer 0.4 l", "keg", 75, "3.50", "72.00", "30.00"),
    ("Radler 0,5 l", "Shandy 0.5 l", "crate", 20, "3.50", "17.90", "3.10"),
    ("Bier alkoholfrei 0,5 l", "Alcohol-free beer 0.5 l", "crate", 20, "3.50", "18.50", "3.10"),
    ("Mineralwasser 0,7 l", "Mineral water 0.7 l", "crate", 12, "2.50", "6.90", "3.30"),
    ("Apfelschorle 0,5 l", "Apple spritzer 0.5 l", "crate", 20, "2.50", "14.80", "4.50"),
    ("Limonade 0,33 l", "Lemonade 0.33 l", "crate", 24, "2.00", "15.60", "5.10"),
    ("Weißwein 0,2 l", "White wine 0.2 l", "bottle", 5, "4.00", "6.40", None),
    ("Sekt 0,1 l", "Sparkling wine 0.1 l", "bottle", 7, "3.00", "5.90", None),
)
# What came with each of the two deliveries of the finished event, in the order of ``DRINKS``
DELIVERED = ((1, 2, 1, 3, 1, 1, 5, 3), (0, 0, 0, 1, 1, 0, 0, 0))
# Full containers returned, then portions left over, given away and broken
RESTS = (
    (0, 34, 6, 1),
    (1, 7, 0, 0),
    (0, 7, 2, 0),
    (1, 4, 12, 0),
    (0, 12, 0, 2),
    (0, 9, 0, 1),
    (2, 3, 0, 0),
    (1, 2, 5, 0),
)
# Ledger accounts of the shipped chart, by number
ENTRANCE_LEDGER, FOOD_LEDGER, DRINKS_LEDGER = "42010", "42051", "42052"
# Days since the event
EVENT_DAY = 12
# Notes and coins of the change every register starts with: 100 €
FLOAT = {1000: 4, 500: 6, 200: 10, 100: 5, 50: 10}


@dataclass(frozen=True)
class _Crew:
    """The members of the group who handle the registers.

    :param db: Database session.
    :param settings: Settings naming the file store.
    :param group: The group.
    :param members: Its members in the order of ``MEMBERS``.
    """

    db: Session
    settings: Settings
    group: Group
    members: list[tuple[Membership, User]]

    def person(self, index: int) -> Person:
        """Names a member.

        :param index: Their place in ``members``.
        :return: The person.
        """
        return Person(membership_id=self.members[index][0].id)

    def context(self, index: int) -> GroupContext:
        """Lets a member act.

        :param index: Their place in ``members``.
        :return: Group context with the rights for the registers.
        """
        membership, user = self.members[index]
        return GroupContext(self.group, user, membership, frozenset({READ, OWN, CASH}))

    def count(
        self,
        register: PlanningCashRegister,
        kind: CashCountKind,
        pieces: dict[int, int],
        hour: int,
        note: str = "",
    ) -> None:
        """Counts a register on the day of the event, by the members 2 and 4.

        :param register: The register.
        :param kind: Change, taken out or end.
        :param pieces: How many of each note and coin.
        :param hour: Hour of the day.
        :param note: Note of the count.
        """
        day = today() - timedelta(days=EVENT_DAY)
        with acting_as(self.db, self.members, 2):
            cash.save_count(
                self.db,
                self.context(2),
                register,
                cash.CountValues(
                    kind,
                    pieces,
                    counted_at=_local(day, hour),
                    people=[self.person(2), self.person(4)],
                    note=note,
                ),
            )

    def confirm(self, register: PlanningCashRegister, *indexes: int) -> None:
        """Confirms the figures of a register.

        :param register: The register.
        :param indexes: Places of the members in ``members``; the second one closes it.
        """
        for index in indexes:
            with acting_as(self.db, self.members, index):
                cash.confirm(
                    self.db, self.context(index), self.settings, register, register.version
                )


def _members(db: Session, group: Group) -> list[tuple[Membership, User]]:
    """Reads the invented members of a group.

    :param db: Database session.
    :param group: The group.
    :return: Memberships and users in the order of ``MEMBERS``.
    """
    rows = db.execute(
        select(Membership, User)
        .join(User, User.id == Membership.user_id)
        .where(
            Membership.group_id == group.id,
            User.oidc_subject.startswith(f"{SUBJECT_PREFIX}{group.slug}:"),
        )
        .order_by(User.oidc_subject)
    )
    return [(membership, user) for membership, user in rows]


def seed_cash_registers(
    db: Session, settings: Settings, group: Group, demo_books: bool = True
) -> None:
    """Writes the registers of one group; the caller commits.

    :param db: Database session.
    :param settings: Settings naming the file store, for the sheets and the receipt.
    :param group: The group, with the module ``organisation`` and at least five members.
    :param demo_books: Whether the books of the account are those of the demo; the registers name
        no accounts of a real club (#1142).
    """
    crew = _Crew(db, settings, group, _members(db, group))
    text = {key: both[int(english(group))] for key, both in TEXTS.items()}
    choices = booking_choices(db, group) if demo_books else None
    # Accounts of the books by their number; the demo has one cash box, the money goes there
    ledgers: dict[str, uuid.UUID] = {}
    box = None
    if choices is not None:
        ledgers = {row.label.split()[0]: row.id for row in choices.ledgers}
        box = next((row.id for row in choices.money_accounts if row.label == "Barkasse"), None)
    day = today() - timedelta(days=EVENT_DAY)
    event = create_project(
        db,
        group,
        ProjectValues(
            name=text["event"],
            kind=ProjectKind.EVENT,
            location=text["place"],
            event_starts_on=day,
            status=ProjectStatus.DONE,
            closed_on=day + timedelta(days=3),
            lead=crew.person(0),
        ),
    )

    def register(
        project: PlanningProject,
        name: str,
        lines: Sequence[tuple[str, str]],
        *people: int,
    ) -> PlanningCashRegister:
        """Sets up a register.

        :param project: Its project.
        :param name: Key of its name.
        :param lines: Key of the text and number of the ledger account of each kind of income.
        :param people: Places of the responsible members.
        :return: The register.
        """
        with acting_as(db, crew.members, 0):
            return cash.create_register(
                db,
                group,
                project,
                cash.RegisterValues(
                    text[name],
                    [cash.LineValues(text[key], ledgers.get(number)) for key, number in lines],
                    [crew.person(index) for index in people],
                    money_account_id=box,
                ),
            )

    entrance = register(event, "entrance", [("tickets", ENTRANCE_LEDGER)], 2)
    crew.count(entrance, CashCountKind.FLOAT, FLOAT, 17)
    crew.count(entrance, CashCountKind.FINAL, {2000: 9, 1000: 11, 500: 14, 200: 12, 100: 6}, 22)
    crew.confirm(entrance, 2, 0)

    counter = register(event, "counter", [("food", FOOD_LEDGER), ("drinks", DRINKS_LEDGER)], 2, 4)
    crew.count(counter, CashCountKind.FLOAT, FLOAT, 17)
    crew.count(counter, CashCountKind.SKIM, {5000: 4, 2000: 10}, 20, text["skim"])
    with acting_as(db, crew.members, 4):
        cash.save_expense(
            db,
            crew.context(4),
            settings,
            counter,
            text["ice"],
            Decimal("11.96"),
            cash.Upload(photo_jpeg(text["receipt"], (232, 228, 214)), "bon.jpg"),
        )
    crew.count(
        counter,
        CashCountKind.FINAL,
        {5000: 2, 2000: 12, 1000: 9, 500: 13, 200: 21, 100: 17, 50: 9, 20: 4, 10: 6, 2: 1, 1: 2},
        23,
    )
    income = cash.result_of(counter).income
    drinks_share = Decimal("402.50")
    with acting_as(db, crew.members, 4):
        food, bar = counter.lines
        cash.split_income(
            db, counter, {food.id: income - drinks_share, bar.id: drinks_share}, text["basis"]
        )
    crew.confirm(counter, 4, 0)

    cake = register(event, "cake", [("cakes", FOOD_LEDGER)], 4)
    crew.count(cake, CashCountKind.FLOAT, FLOAT, 14)
    crew.count(cake, CashCountKind.FINAL, {2000: 3, 1000: 8, 500: 9, 200: 18, 100: 7, 50: 12}, 18)
    crew.confirm(cake, 2)

    coming = db.scalar(
        select(PlanningProject).where(
            PlanningProject.group_id == group.id, PlanningProject.name == say(group)("fest_now")
        )
    )
    if coming is not None:
        register(coming, "kitchen", [("food", FOOD_LEDGER)], 2, 3)
        bar_register = register(coming, "bar", [("drinks", DRINKS_LEDGER)], 4)
        with acting_as(db, crew.members, 0):
            _seed_articles(db, coming, bar_register.id, None)
    with acting_as(db, crew.members, 4):
        _seed_consumption(db, event, _seed_articles(db, event, counter.id, bar.id), text)


def _seed_articles(
    db: Session, project: PlanningProject, register_id: uuid.UUID, line_id: uuid.UUID | None
) -> list[uuid.UUID]:
    """Writes the price list of the drinks of an event.

    :param db: Database session.
    :param project: The event.
    :param register_id: Register that sells them.
    :param line_id: Its kind of income for drinks, when it sells food as well.
    :return: The articles in the order of ``DRINKS``.
    """
    language = int(english(db.get_one(Group, project.group_id)))
    return [
        drinks.create_article(
            db,
            project,
            drinks.ArticleValues(
                name=row[language],
                container=DrinkContainer(row[2]),
                portions=Decimal(row[3]),
                price=Decimal(row[4]),
                purchase_price=Decimal(row[5]),
                deposit=Decimal(row[6]) if row[6] else None,
                register_id=register_id,
                line_id=line_id,
            ),
        ).id
        for row in DRINKS
    ]


def _seed_consumption(
    db: Session, event: PlanningProject, articles: list[uuid.UUID], text: dict[str, str]
) -> None:
    """Writes both deliveries of the finished event and what was left at the end.

    :param db: Database session.
    :param event: The event.
    :param articles: Its articles in the order of ``DRINKS``.
    :param text: Texts in the language of the group.
    """
    day = today() - timedelta(days=EVENT_DAY)
    came = (day - timedelta(days=1), "supplier"), (day, "again")
    for numbers, (delivered_on, note) in zip(DELIVERED, came, strict=True):
        quantities = dict(zip(articles, numbers, strict=True))
        drinks.create_delivery(
            db, event, drinks.DeliveryValues(delivered_on, quantities, text[note])
        )
    drinks.save_rests(
        db,
        event,
        {
            key: drinks.RestValues(returned, Decimal(left), Decimal(free), Decimal(broken), 1)
            for key, (returned, left, free, broken) in zip(articles, RESTS, strict=True)
        },
    )
