# SPDX-License-Identifier: AGPL-3.0-or-later
"""JSON routes of the shared instrument list and its synonyms (#920).

The list belongs to the whole installation. Two sets of routes maintain it with the functions of
``tutti.admin.instruments``, the same ones the web pages call:

* ``/api/v1/g/{slug}/instruments``: the group. Whoever writes in the score archive (or runs the
  group while the archive is off, ``modules.may_manage_instruments``) reads the list with the
  standard synonyms and those of the own account, adds synonyms of the own account and, while the
  installation has a single account, adds, orders and sorts instruments into registers. With
  several accounts the list is the business of the app admin (403). Whoever writes in the
  inventory reads the list as well, to choose the instrument of an item (#1398).
* ``/api/v1/admin/instruments``: the app admin of the installation. The same steps plus renaming
  and deleting; synonyms are the standard ones that count in every account.

A name that is taken or an instrument in use is a 409, a tuning in the name a 422, an unknown
instrument or synonym a 404.
"""

import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Response, status
from pydantic import Field, model_validator
from sqlalchemy.orm import Session

from tutti.access import ApiAdminUser
from tutti.admin import instruments
from tutti.api.models import Omittable, RequestModel, ResponseModel, Shown
from tutti.db import DbSession
from tutti.groups.accounts import accounts_visible
from tutti.i18n import _
from tutti.input_limits import MAX_IDS, MAX_NAME_LENGTH
from tutti.models import Instrument, InstrumentSection, InstrumentSynonym
from tutti.modules import (
    ApiInstrumentsAccess,
    ApiInstrumentsReadAccess,
    may_manage_instruments,
)

# Name or spelling of an instrument; the functions behind the routes check it (#1233)
Name = Annotated[str, Shown(max_length=MAX_NAME_LENGTH)]

router = APIRouter(prefix="/api/v1/g/{slug}/instruments", tags=["groups"])
admin_router = APIRouter(prefix="/api/v1/admin/instruments", tags=["admin"])


class InstrumentSynonymOut(ResponseModel):
    """A spelling of an instrument the import assistant recognises (#920)."""

    id: uuid.UUID
    synonym: str
    tuning: str | None = Field(description="Tuning the spelling carries, e.g. `B`, else `null`")
    scope: Literal["standard", "own"] = Field(
        description="`standard` counts in every account, `own` only in the account of the group"
    )


class InstrumentOut(ResponseModel):
    """An instrument of the shared list with the synonyms that count for the caller (#920)."""

    id: uuid.UUID
    name: str
    section: InstrumentSection
    position: int = Field(description="Place in the list, ascending")
    synonyms: list[InstrumentSynonymOut]


class InstrumentListOut(ResponseModel):
    """The shared instrument list in score order (#920)."""

    instruments: list[InstrumentOut]
    can_add: bool = Field(
        description="Whether the caller may add, order and sort instruments: `false` for a group "
        "of an installation with several accounts, where only the app admin does, and for who "
        "reads the list only for the inventory"
    )


class InstrumentCreateIn(RequestModel):
    """A new instrument (#920)."""

    name: Name = Field(min_length=1, description="Name without tuning, unique ignoring case")
    section: InstrumentSection = Field(
        default=InstrumentSection.SONSTIGES, description="Register of the instrument"
    )
    after: Annotated[str, Shown(max_length=36)] = Field(
        default="",
        description="Place: empty for after the last instrument of the register, `start` for the "
        "top, otherwise the id of the instrument it follows (404 for an unknown one)",
    )


class InstrumentOrderIn(RequestModel):
    """The new order of the list (#920)."""

    ids: Annotated[list[uuid.UUID], Shown(max_items=MAX_IDS)] = Field(
        description="Instrument ids first to last; instruments left out follow in their order"
    )


class InstrumentMoveIn(RequestModel):
    """One step in the list (#920)."""

    direction: Literal["up", "down"]


class InstrumentSectionIn(RequestModel):
    """A new register for an instrument (#920)."""

    section: InstrumentSection


class InstrumentUpdateIn(RequestModel):
    """Changes of an instrument by the app admin; at least one field (#920)."""

    name: Omittable[Name] = Field(
        default=None, min_length=1, description="New name, without tuning"
    )
    section: Omittable[InstrumentSection] = Field(default=None, description="New register")

    @model_validator(mode="after")
    def at_least_one(self) -> "InstrumentUpdateIn":
        """Refuses an empty change.

        :return: The model.
        :raises ValueError: When neither ``name`` nor ``section`` is sent (answers 422).
        """
        if self.name is None and self.section is None:
            raise ValueError(_("name oder section ist nötig"))
        return self


class SynonymIn(RequestModel):
    """A new spelling for an instrument (#920)."""

    synonym: Name = Field(min_length=1, description="Spelling, unique within its scope")


def instrument_out(instrument: Instrument, account_id: uuid.UUID | None) -> InstrumentOut:
    """Builds the answer for one instrument.

    :param instrument: The instrument, its synonyms loaded.
    :param account_id: Account of the group, ``None`` for the app administration.
    :return: The instrument with the synonyms that count for the caller.
    """
    return InstrumentOut(
        id=instrument.id,
        name=instrument.name,
        section=instrument.section,
        position=instrument.sort_order,
        synonyms=[
            InstrumentSynonymOut(
                id=item.id,
                synonym=item.synonym,
                tuning=item.tuning,
                scope="standard" if item.account_id is None else "own",
            )
            for item in instruments.visible_synonyms(instrument, account_id)
        ],
    )


def list_out(db: Session, account_id: uuid.UUID | None, can_add: bool) -> InstrumentListOut:
    """Builds the answer for the whole list.

    :param db: Database session.
    :param account_id: Account of the group, ``None`` for the app administration.
    :param can_add: Whether the caller may change the list itself.
    :return: The list in score order.
    """
    return InstrumentListOut(
        instruments=[instrument_out(item, account_id) for item in instruments.list_instruments(db)],
        can_add=can_add,
    )


def reload(db: Session, instrument: Instrument) -> Instrument:
    """Loads an instrument again with its synonyms after a change.

    :param db: Database session.
    :param instrument: The instrument changed.
    :return: The instrument with fresh synonyms.
    """
    db.refresh(instrument)
    return instrument


def own_synonym_of(
    synonym: instruments.SynonymByPath, account_id: uuid.UUID | None
) -> InstrumentSynonym:
    """Lets a caller delete only the synonyms of their own scope.

    :param synonym: Synonym from the path.
    :param account_id: Account of the group, ``None`` for the app administration (standard).
    :return: The synonym.
    :raises HTTPException: 404 for a standard synonym of a group or a synonym of another scope.
    """
    if synonym.account_id != account_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND)
    return synonym


# --- Group ----------------------------------------------------------------------------------


@router.get("")
def get_instruments(ctx: ApiInstrumentsReadAccess, db: DbSession) -> InstrumentListOut:
    """Reads the shared instrument list with the synonyms that count for the group.

    :param ctx: Group context of a member who maintains the instruments or writes in the inventory.
    :param db: Database session of the request.
    :return: The instruments in score order.
    """
    can_add = may_manage_instruments(ctx) and not accounts_visible(db)
    return list_out(db, ctx.group.account_id, can_add)


@router.post("", status_code=status.HTTP_201_CREATED)
def post_instrument(
    body: InstrumentCreateIn, ctx: ApiInstrumentsAccess, db: DbSession
) -> InstrumentOut:
    """Adds an instrument at a place of the list.

    :param body: Name, register and place.
    :param ctx: Group context of a member who maintains the instruments.
    :param db: Database session of the request.
    :return: The new instrument.
    :raises HTTPException: 403 with several accounts, 409 for a name that exists, 422 for one that
        carries a tuning, 404 for an unknown ``after``.
    """
    instruments.refuse_shared_list(db)
    created = instruments.add_instrument(db, body.name, body.section, body.after)
    return instrument_out(created, ctx.group.account_id)


@router.put("/order")
def put_instrument_order(
    body: InstrumentOrderIn, ctx: ApiInstrumentsAccess, db: DbSession
) -> InstrumentListOut:
    """Saves a new order of the list.

    :param body: The ids first to last.
    :param ctx: Group context of a member who maintains the instruments.
    :param db: Database session of the request.
    :return: The list in its new order.
    :raises HTTPException: 403 with several accounts, 422 for an unknown or repeated id.
    """
    instruments.refuse_shared_list(db)
    instruments.reorder_instruments(db, body.ids)
    return list_out(db, ctx.group.account_id, True)


@router.post("/{instrument_id}/move")
def post_instrument_move(
    body: InstrumentMoveIn,
    ctx: ApiInstrumentsAccess,
    instrument: instruments.InstrumentByPath,
    db: DbSession,
) -> InstrumentListOut:
    """Moves an instrument one place up or down; the first and last stay where they are.

    :param body: The direction.
    :param ctx: Group context of a member who maintains the instruments.
    :param instrument: Instrument from the path.
    :param db: Database session of the request.
    :return: The list in its new order.
    :raises HTTPException: 403 with several accounts, 404 for an unknown instrument.
    """
    instruments.refuse_shared_list(db)
    instruments.move_instrument(db, instrument, body.direction)
    return list_out(db, ctx.group.account_id, True)


@router.patch("/{instrument_id}")
def patch_instrument(
    body: InstrumentSectionIn,
    ctx: ApiInstrumentsAccess,
    instrument: instruments.InstrumentByPath,
    db: DbSession,
) -> InstrumentOut:
    """Changes the register of an instrument.

    :param body: The new register.
    :param ctx: Group context of a member who maintains the instruments.
    :param instrument: Instrument from the path.
    :param db: Database session of the request.
    :return: The instrument.
    :raises HTTPException: 403 with several accounts, 404 for an unknown instrument.
    """
    instruments.refuse_shared_list(db)
    instruments.update_instrument(db, instrument, body.section)
    return instrument_out(instrument, ctx.group.account_id)


@router.post("/{instrument_id}/synonyms", status_code=status.HTTP_201_CREATED)
def post_synonym(
    body: SynonymIn,
    ctx: ApiInstrumentsAccess,
    instrument: instruments.InstrumentByPath,
    db: DbSession,
) -> InstrumentOut:
    """Adds a synonym that counts in the account of the group.

    :param body: The spelling.
    :param ctx: Group context of a member who maintains the instruments.
    :param instrument: Instrument from the path.
    :param db: Database session of the request.
    :return: The instrument with its synonyms.
    :raises HTTPException: 409 when the spelling is taken, 404 for an unknown instrument.
    """
    instruments.add_synonym(db, instrument, body.synonym, ctx.group.account_id)
    return instrument_out(reload(db, instrument), ctx.group.account_id)


@router.delete("/{instrument_id}/synonyms/{synonym_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_synonym(
    ctx: ApiInstrumentsAccess, synonym: instruments.SynonymByPath, db: DbSession
) -> Response:
    """Deletes a synonym of the account of the group; the standard synonyms stay.

    :param ctx: Group context of a member who maintains the instruments.
    :param synonym: Synonym from the path.
    :param db: Database session of the request.
    :return: Empty answer.
    :raises HTTPException: 404 for a standard synonym, one of another account or an unknown one.
    """
    instruments.delete_synonym(db, own_synonym_of(synonym, ctx.group.account_id))
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# --- App admin ------------------------------------------------------------------------------


@admin_router.get("")
def get_admin_instruments(_user: ApiAdminUser, db: DbSession) -> InstrumentListOut:
    """Reads the shared instrument list with the standard synonyms.

    :param _user: App admin of the token.
    :param db: Database session of the request.
    :return: The instruments in score order.
    """
    return list_out(db, None, True)


@admin_router.post("", status_code=status.HTTP_201_CREATED)
def post_admin_instrument(
    body: InstrumentCreateIn, _user: ApiAdminUser, db: DbSession
) -> InstrumentOut:
    """Adds an instrument at a place of the list.

    :param body: Name, register and place.
    :param _user: App admin of the token.
    :param db: Database session of the request.
    :return: The new instrument.
    :raises HTTPException: 409 for a name that exists, 422 for one that carries a tuning, 404 for
        an unknown ``after``.
    """
    return instrument_out(instruments.add_instrument(db, body.name, body.section, body.after), None)


@admin_router.put("/order")
def put_admin_instrument_order(
    body: InstrumentOrderIn, _user: ApiAdminUser, db: DbSession
) -> InstrumentListOut:
    """Saves a new order of the list.

    :param body: The ids first to last.
    :param _user: App admin of the token.
    :param db: Database session of the request.
    :return: The list in its new order.
    :raises HTTPException: 422 for an unknown or repeated id.
    """
    instruments.reorder_instruments(db, body.ids)
    return list_out(db, None, True)


@admin_router.post("/{instrument_id}/move")
def post_admin_instrument_move(
    body: InstrumentMoveIn,
    _user: ApiAdminUser,
    instrument: instruments.InstrumentByPath,
    db: DbSession,
) -> InstrumentListOut:
    """Moves an instrument one place up or down; the first and last stay where they are.

    :param body: The direction.
    :param _user: App admin of the token.
    :param instrument: Instrument from the path.
    :param db: Database session of the request.
    :return: The list in its new order.
    :raises HTTPException: 404 for an unknown instrument.
    """
    instruments.move_instrument(db, instrument, body.direction)
    return list_out(db, None, True)


@admin_router.patch("/{instrument_id}")
def patch_admin_instrument(
    body: InstrumentUpdateIn,
    _user: ApiAdminUser,
    instrument: instruments.InstrumentByPath,
    db: DbSession,
) -> InstrumentOut:
    """Renames an instrument for all groups and/or changes its register.

    :param body: The new name and/or register.
    :param _user: App admin of the token.
    :param instrument: Instrument from the path.
    :param db: Database session of the request.
    :return: The instrument.
    :raises HTTPException: 409 when the new name exists, 422 when it carries a tuning, 404 for an
        unknown instrument.
    """
    if body.name is not None:
        instruments.rename_instrument(db, instrument, body.name)
    if body.section is not None:
        instruments.update_instrument(db, instrument, body.section)
    return instrument_out(instrument, None)


@admin_router.delete("/{instrument_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_admin_instrument(
    _user: ApiAdminUser, instrument: instruments.InstrumentByPath, db: DbSession
) -> Response:
    """Deletes an instrument that no file or member uses.

    :param _user: App admin of the token.
    :param instrument: Instrument from the path.
    :param db: Database session of the request.
    :return: Empty answer.
    :raises HTTPException: 409 while the instrument is in use, 404 for an unknown one.
    """
    instruments.delete_instrument(db, instrument)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@admin_router.post("/{instrument_id}/synonyms", status_code=status.HTTP_201_CREATED)
def post_admin_synonym(
    body: SynonymIn,
    _user: ApiAdminUser,
    instrument: instruments.InstrumentByPath,
    db: DbSession,
) -> InstrumentOut:
    """Adds a standard synonym that counts in every account.

    :param body: The spelling.
    :param _user: App admin of the token.
    :param instrument: Instrument from the path.
    :param db: Database session of the request.
    :return: The instrument with its standard synonyms.
    :raises HTTPException: 409 when the spelling is taken anywhere, 404 for an unknown instrument.
    """
    instruments.add_synonym(db, instrument, body.synonym, None)
    return instrument_out(reload(db, instrument), None)


@admin_router.delete(
    "/{instrument_id}/synonyms/{synonym_id}", status_code=status.HTTP_204_NO_CONTENT
)
def delete_admin_synonym(
    _user: ApiAdminUser, synonym: instruments.SynonymByPath, db: DbSession
) -> Response:
    """Deletes a standard synonym; the synonyms of an account belong to its owners.

    :param _user: App admin of the token.
    :param synonym: Synonym from the path.
    :param db: Database session of the request.
    :return: Empty answer.
    :raises HTTPException: 404 for a synonym of an account or an unknown one.
    """
    instruments.delete_synonym(db, own_synonym_of(synonym, None))
    return Response(status_code=status.HTTP_204_NO_CONTENT)
