# SPDX-License-Identifier: AGPL-3.0-or-later
"""JSON routes for the books of an account below ``/api/v1/accounts/{account_id}/books`` (#1390).

For owners of the account and app admins; for everybody else the account answers 404. An assistant
may read which legal entities keep books, but changes nothing: that decides who sees which books.
Which group leads some books is changed with ``PUT /accounts/{account_id}/modules/{key}/group``.
"""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response, status
from pydantic import Field

from tutti.access import is_assistant_call, refuse_assistant_call
from tutti.api.accounts import ManagedAccount
from tutti.api.models import RequestModel, ResponseModel, Shown
from tutti.api.schemas import AccountGroupOut
from tutti.db import DbSession
from tutti.groups.service import MAX_SLUG_LENGTH
from tutti.i18n import _
from tutti.modules.buchhaltung import books_admin
from tutti.modules.buchhaltung.answers import api_change
from tutti.modules.buchhaltung.books_admin import BooksView

router = APIRouter(prefix="/api/v1/accounts/{account_id}/books", tags=["accounts"])

EntityName = Annotated[str, Shown(max_length=books_admin.MAX_NAME_LENGTH)]
GroupSlug = Annotated[str, Shown(max_length=MAX_SLUG_LENGTH)]


class AccountBooksOut(ResponseModel):
    """The books of one legal entity of an account."""

    id: uuid.UUID
    name: str = Field(description="The legal entity; the books of the club are called like it")
    main: bool = Field(description="The books of the club itself, neither renamed nor deleted")
    groups: list[AccountGroupOut] = Field(description="Groups that book in them")
    leading_group: AccountGroupOut | None = Field(
        description="The group whose roles decide who sees the books, `null` while there is none"
    )
    enabled: bool = Field(description="The leading group has the bookkeeping switched on")
    deletable: bool = Field(description="Nobody has booked anything in them")


class AccountBooksIn(RequestModel):
    """The books of a further legal entity."""

    name: EntityName = Field(description="Name of the legal entity")
    group: GroupSlug = Field(description="Slug of the group that leads the books from now on")


class AccountBooksPatch(RequestModel):
    """A new name for the books of a further legal entity."""

    name: EntityName = Field(description="Name of the legal entity")


class BooksGroupIn(RequestModel):
    """The group that some books are assigned."""

    group: GroupSlug = Field(description="Slug of a group of the account")


def _refuse(assistant: Annotated[bool, Depends(is_assistant_call)]) -> None:
    """Closes a change to an AI assistant.

    :param assistant: Whether the call comes through the MCP server.
    :raises HTTPException: 403 for an assistant.
    """
    refuse_assistant_call(assistant, _("Das Verwalten der getrennten Buchhaltung"))


ByPerson = Depends(_refuse)


def books_out(view: BooksView) -> AccountBooksOut:
    """Builds the response model of some books.

    :param view: The books with their groups.
    :return: The model.
    """
    return AccountBooksOut(
        id=view.id,
        name=view.name,
        main=view.main,
        groups=[AccountGroupOut(slug=group.slug, name=group.name) for group in view.groups],
        leading_group=(
            AccountGroupOut(slug=view.leader.slug, name=view.leader.name) if view.leader else None
        ),
        enabled=view.enabled,
        deletable=view.deletable,
    )


def _one(db: DbSession, account: ManagedAccount, books_id: uuid.UUID) -> AccountBooksOut:
    """Builds the answer after a change of some books.

    :param db: Database session.
    :param account: The account.
    :param books_id: The books.
    :return: The model.
    """
    return next(
        books_out(view) for view in books_admin.list_books(db, account) if view.id == books_id
    )


@router.get("")
def get_books(account: ManagedAccount, db: DbSession) -> list[AccountBooksOut]:
    """Lists the books of the legal entities of an account.

    :param account: Account from the path.
    :param db: Database session of the request.
    :return: The books of the club first, the others by name.
    """
    return [books_out(view) for view in books_admin.list_books(db, account)]


@router.post("", status_code=status.HTTP_201_CREATED, dependencies=[ByPerson])
def post_books(
    request: Request, account: ManagedAccount, db: DbSession, body: AccountBooksIn
) -> AccountBooksOut:
    """Creates the books of a further legal entity, e.g. of the friends' association.

    :param request: Current request.
    :param account: Account from the path.
    :param db: Database session of the request.
    :param body: Name and leading group.
    :return: The new books.
    :raises HTTPException: 404 for an unknown group, 409 or 422 with the reason.
    """
    with api_change(db):
        group = books_admin.group_in_account(db, account, body.group)
        books = books_admin.create_books(db, request.app.state.settings, account, body.name, group)
        books_id = books.id
    return _one(db, account, books_id)


@router.patch("/{books_id}", dependencies=[ByPerson])
def patch_books(
    account: ManagedAccount, db: DbSession, books_id: uuid.UUID, body: AccountBooksPatch
) -> AccountBooksOut:
    """Renames the legal entity of some books.

    :param account: Account from the path.
    :param db: Database session of the request.
    :param books_id: The books.
    :param body: The new name.
    :return: The books.
    :raises HTTPException: 404 for unknown books, 409 or 422 with the reason.
    """
    with api_change(db):
        books = books_admin.books_in_account(db, account, books_id)
        books_admin.rename_books(db, account, books, body.name)
    return _one(db, account, books_id)


@router.post("/{books_id}/groups", dependencies=[ByPerson])
def post_books_group(
    request: Request,
    account: ManagedAccount,
    db: DbSession,
    books_id: uuid.UUID,
    body: BooksGroupIn,
) -> list[AccountBooksOut]:
    """Assigns a group of the account to some books and takes it out of its former ones.

    What is booked stays where it is, open proposals come along.

    :param request: Current request.
    :param account: Account from the path.
    :param db: Database session of the request.
    :param books_id: The books.
    :param body: The group.
    :return: All books of the account after the change.
    :raises HTTPException: 404 for unknown books or an unknown group, 409 with the reason.
    """
    with api_change(db):
        books = books_admin.books_in_account(db, account, books_id)
        group = books_admin.group_in_account(db, account, body.group)
        books_admin.add_group(db, request.app.state.settings, account, books, group)
    return [books_out(view) for view in books_admin.list_books(db, account)]


@router.delete("/{books_id}", status_code=status.HTTP_204_NO_CONTENT, dependencies=[ByPerson])
def delete_books(
    request: Request, account: ManagedAccount, db: DbSession, books_id: uuid.UUID
) -> Response:
    """Deletes books nobody has booked in; their groups go to the books of the club.

    :param request: Current request.
    :param account: Account from the path.
    :param db: Database session of the request.
    :param books_id: The books.
    :return: Empty answer.
    :raises HTTPException: 404 for unknown books, 409 with the reason.
    """
    with api_change(db):
        books = books_admin.books_in_account(db, account, books_id)
        books_admin.delete_books(db, request.app.state.settings, account, books)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
