# SPDX-License-Identifier: AGPL-3.0-or-later
"""Charts of accounts Tutti ships, as data files next to this one (#693).

``skr42.toml`` is a selection for music clubs, a club may also start with an empty chart. The file
is only read when a chart is loaded into the books of a club, later changes of the file change
nothing there.
"""

import tomllib
from dataclasses import dataclass
from functools import cache
from importlib.resources import files

from tutti.models import EntryDirection, LedgerKind, Sphere, TaxKey

SKR42 = "skr42"
CHARTS = (SKR42,)


@dataclass(frozen=True)
class ChartGroup:
    """A group of accounts of a chart (#701).

    :param name: German name.
    :param direction: Whether it is for income or for expenses.
    """

    name: str
    direction: EntryDirection


@dataclass(frozen=True)
class ChartAccount:
    """One account of a chart.

    :param number: Account number as DATEV prints it, without the space.
    :param name: German name.
    :param kind: What the account stands for.
    :param sphere: Usual sphere, ``None`` when it has none.
    :param tax_key: Usual tax key of a club that charges VAT.
    :param group: Name of its group, ``None`` for money and what only passes through.
    """

    number: str
    name: str
    kind: LedgerKind
    sphere: Sphere | None
    tax_key: TaxKey | None
    group: str | None


def _read(chart: str) -> dict[str, list[dict[str, str]]]:
    """Reads the file of a chart.

    :param chart: Key from ``CHARTS``.
    :return: Its tables.
    :raises LookupError: For an unknown chart.
    """
    if chart not in CHARTS:
        raise LookupError(chart)
    return tomllib.loads(files(__package__).joinpath(f"{chart}.toml").read_text("utf-8"))


@cache
def chart_groups(chart: str) -> tuple[ChartGroup, ...]:
    """Reads the groups of a chart.

    :param chart: Key from ``CHARTS``.
    :return: Groups in the order they are shown.
    :raises LookupError: For an unknown chart.
    """
    return tuple(
        ChartGroup(name=row["name"], direction=EntryDirection(row["direction"]))
        for row in _read(chart)["groups"]
    )


@cache
def chart_accounts(chart: str) -> tuple[ChartAccount, ...]:
    """Reads the accounts of a chart.

    :param chart: Key from ``CHARTS``.
    :return: Accounts in the order of the file.
    :raises LookupError: For an unknown chart.
    """
    return tuple(
        ChartAccount(
            number=row["number"],
            name=row["name"],
            kind=LedgerKind(row["kind"]),
            sphere=Sphere(row["sphere"]) if "sphere" in row else None,
            tax_key=TaxKey(row["tax"]) if "tax" in row else None,
            group=row.get("group"),
        )
        for row in _read(chart)["accounts"]
    )
