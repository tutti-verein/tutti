# SPDX-License-Identifier: AGPL-3.0-or-later
"""Page about the books of an account below ``/accounts/{account_id}/books`` (#1390).

Linked from the page of the account and from the app administration. An owner of the account or an
app admin adds the books of a further legal entity, assigns groups, names the leading group,
renames the books and deletes them again while nobody has booked in them. For everybody else the
account does not exist (404). A refused form goes back with a toast and opens again
(``answers.page_change``). The API does the same things (``books_admin_api.py``).
"""

import uuid
from typing import Annotated

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from tutti.auth.session import CurrentUser
from tutti.db import DbSession
from tutti.groups.account_routes import OwnAccount
from tutti.groups.accounts import STANDARD_ACCOUNT, groups_of
from tutti.i18n import _
from tutti.models import AccountState
from tutti.modules.buchhaltung import books_admin
from tutti.modules.buchhaltung.answers import page_change
from tutti.templating import templates

router = APIRouter(prefix="/accounts/{account_id}/books", tags=["accounting"])

Text = Annotated[str, Form(max_length=books_admin.MAX_NAME_LENGTH + 100)]


def books_path(account: OwnAccount) -> str:
    """Builds the path of the page.

    :param account: The account.
    :return: Path without the host.
    """
    return f"/accounts/{account.id}/books"


@router.get("", response_class=HTMLResponse)
def books_page(
    request: Request, user: CurrentUser, account: OwnAccount, db: DbSession
) -> HTMLResponse:
    """Shows the legal entities of the account with their groups.

    :param request: Current request.
    :param user: Logged-in owner or app admin.
    :param account: Account from the path.
    :param db: Database session of the request.
    :return: Rendered page.
    """
    return templates.TemplateResponse(
        request,
        "buchhaltung/account_books.html",
        {
            "user": user,
            "account": account,
            "books": books_admin.list_books(db, account),
            "groups": groups_of(db, account),
            "base": books_path(account),
            "max_name": books_admin.MAX_NAME_LENGTH,
            # The books of the club are called like the account, also in reports and transfers
            "unnamed": account.name == STANDARD_ACCOUNT,
            "can_edit": account.state == AccountState.ACTIVE,
        },
    )


@router.post("")
def add_books(
    request: Request, account: OwnAccount, db: DbSession, name: Text = "", group: Text = ""
) -> RedirectResponse:
    """Creates the books of a further legal entity.

    :param request: Current request.
    :param account: Account from the path.
    :param db: Database session of the request.
    :param name: The legal entity.
    :param group: Slug of the group that leads the books.
    :return: Redirect to the page with a toast.
    """
    settings = request.app.state.settings
    return page_change(
        request,
        db,
        books_path(account),
        lambda: books_admin.create_books(
            db, settings, account, name, books_admin.group_in_account(db, account, group)
        ),
        _("Buchhaltung angelegt. Richte sie jetzt in der führenden Gruppe ein."),
    )


@router.post("/{books_id}")
def rename_books(
    request: Request, account: OwnAccount, db: DbSession, books_id: uuid.UUID, name: Text = ""
) -> RedirectResponse:
    """Renames the legal entity of some books.

    :param request: Current request.
    :param account: Account from the path.
    :param db: Database session of the request.
    :param books_id: The books.
    :param name: The new name.
    :return: Redirect to the page with a toast.
    """
    return page_change(
        request,
        db,
        books_path(account),
        lambda: books_admin.rename_books(
            db, account, books_admin.books_in_account(db, account, books_id), name
        ),
    )


@router.post("/{books_id}/groups")
def assign_books_group(
    request: Request, account: OwnAccount, db: DbSession, books_id: uuid.UUID, group: Text = ""
) -> RedirectResponse:
    """Assigns a group to some books.

    :param request: Current request.
    :param account: Account from the path.
    :param db: Database session of the request.
    :param books_id: The books.
    :param group: Slug of the group.
    :return: Redirect to the page with a toast.
    """
    return page_change(
        request,
        db,
        books_path(account),
        lambda: books_admin.add_group(
            db,
            request.app.state.settings,
            account,
            books_admin.books_in_account(db, account, books_id),
            books_admin.group_in_account(db, account, group),
        ),
        _("Gruppe zugeordnet."),
    )


@router.post("/{books_id}/leading-group")
def change_books_leader(
    request: Request, account: OwnAccount, db: DbSession, books_id: uuid.UUID, group: Text = ""
) -> RedirectResponse:
    """Names the group that leads some books.

    :param request: Current request.
    :param account: Account from the path.
    :param db: Database session of the request.
    :param books_id: The books.
    :param group: Slug of one of their groups.
    :return: Redirect to the page with a toast.
    """
    return page_change(
        request,
        db,
        books_path(account),
        lambda: books_admin.lead_books(
            db,
            request.app.state.settings,
            account,
            books_admin.books_in_account(db, account, books_id),
            books_admin.group_in_account(db, account, group),
        ),
        _("Führende Gruppe geändert."),
    )


@router.post("/{books_id}/delete")
def delete_books(
    request: Request, account: OwnAccount, db: DbSession, books_id: uuid.UUID
) -> RedirectResponse:
    """Deletes books nobody has booked in.

    :param request: Current request.
    :param account: Account from the path.
    :param db: Database session of the request.
    :param books_id: The books.
    :return: Redirect to the page with a toast.
    """
    return page_change(
        request,
        db,
        books_path(account),
        lambda: books_admin.delete_books(
            db,
            request.app.state.settings,
            account,
            books_admin.books_in_account(db, account, books_id),
        ),
        _("Buchhaltung gelöscht."),
    )
