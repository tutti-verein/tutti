# SPDX-License-Identifier: AGPL-3.0-or-later
"""The one shape of a list that grows, below ``/api/v1`` (#1111).

A list that gets longer with every year of the club comes in pages: ``items``, ``total``, ``page``
and ``per_page``, next to them what belongs to the whole list (a sum, for example). Lists bounded by
one object or by the setup of the club (the parts of a set, the rubrics) stay plain arrays.

A route takes ``Paging`` as a parameter and builds its answer with ``paging.of``::

    found = donors.list_donors(db, account_id, page=paging.page, page_size=paging.per_page)
    return DonorsOut(**paging.of(found.rows, found.total, donor_out))
"""

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Annotated, Any

from fastapi import Depends, Query

from tutti.api.models import ResponseModel

PER_PAGE = 50
MAX_PER_PAGE = 200
# Keeps the offset far away from what the database can count to
MAX_PAGE = 100_000


class PageOut[Item](ResponseModel):
    """One page of a list; subclasses name the item and may add fields about the whole list."""

    items: list[Item]
    total: int
    page: int
    per_page: int


@dataclass(frozen=True)
class PageQuery:
    """The page a request asks for.

    :param page: Number of the page.
    :param per_page: Size of the page.
    """

    page: Annotated[
        int, Query(ge=1, le=MAX_PAGE, description="Page from 1; beyond the last it is empty")
    ] = 1
    per_page: Annotated[int, Query(ge=1, le=MAX_PER_PAGE, description="Items per page")] = PER_PAGE

    @property
    def offset(self) -> int:
        """Counts the items before the page.

        :return: The number of items to skip.
        """
        return (self.page - 1) * self.per_page

    def slice[Row](self, rows: Sequence[Row]) -> Sequence[Row]:
        """Takes the rows of the page out of the whole list.

        :param rows: All rows in their order.
        :return: The rows of the page, empty beyond the last.
        """
        return rows[self.offset : self.offset + self.per_page]

    def of[Row](
        self, rows: Sequence[Row], total: int, make: Callable[[Row], Any] = lambda row: row
    ) -> dict[str, Any]:
        """Fills the fields of a ``PageOut``.

        The lists of the web show the last page to those who ask for one beyond it. An app that
        reads page after page would get the last items twice, so here such a page is empty.

        :param rows: The rows of the page.
        :param total: Number of all matching rows.
        :param make: Turns a row into an item of the answer.
        :return: The fields.
        """
        shown = rows if self.offset < total else ()
        return {
            "items": [make(row) for row in shown],
            "total": total,
            "page": self.page,
            "per_page": self.per_page,
        }

    def cut[Row](
        self, rows: Sequence[Row], make: Callable[[Row], Any] = lambda row: row
    ) -> dict[str, Any]:
        """Fills the fields of a ``PageOut`` from the whole list.

        :param rows: All rows in their order.
        :param make: Turns a row into an item of the answer, called only for the page.
        :return: The fields.
        """
        return self.of(self.slice(rows), len(rows), make)


Paging = Annotated[PageQuery, Depends()]
