# SPDX-License-Identifier: AGPL-3.0-or-later
"""Which legal entity a fee belongs to (#1391).

The card index is common to the account, the money is not: fees, runs and charges of a friends'
association go into its books, with a creditor identifier, a bank account and mandates of its own.
Like a group (``Group.accounting_books_id``) a row names further books only; empty means the club
itself. So everything from before stays as it was, and an instance of the version before that
writes a row during an update means the club, too.
"""

import uuid

from sqlalchemy import ColumnElement, ForeignKeyConstraint, func
from sqlalchemy.ext.hybrid import hybrid_property
from sqlalchemy.orm import Mapped, mapped_column


class OfBooks:
    """Mixin for a row of an account whose money goes into certain books."""

    account_id: Mapped[uuid.UUID]
    # Further books of the account, empty for the main ones; ask ``books_id`` for the books
    accounting_books_id: Mapped[uuid.UUID | None] = mapped_column(index=True)

    @hybrid_property
    def books_id(self) -> uuid.UUID:
        """Books the money goes into.

        :return: Id of the books; the main ones carry the id of the account.
        """
        return self.accounting_books_id or self.account_id

    @books_id.inplace.expression
    @classmethod
    def _books_id_expression(cls) -> ColumnElement[uuid.UUID]:
        """The same for queries.

        :return: The expression.
        """
        return func.coalesce(cls.accounting_books_id, cls.account_id)


def books_key() -> ForeignKeyConstraint:
    """Builds the reference to the books, which never are those of another account.

    :return: Constraint over both columns. Books with fees cannot be deleted
        (``books_admin.delete_books``), only together with the account.
    """
    return ForeignKeyConstraint(
        ["accounting_books_id", "account_id"],
        ["accounting_books.id", "accounting_books.account_id"],
        ondelete="SET NULL (accounting_books_id)",
    )
