# SPDX-License-Identifier: AGPL-3.0-or-later
"""The global instrument list as both administration areas use it.

Instruments and synonyms belong to the whole app. Editors may add instruments and synonyms
(group administration), renaming and deleting is left to app admins (app administration). The
functions here do the database work and leave rights and redirects to the routes.

An instrument has no tuning (#282): "Klarinette in B" is refused as a name, the tuning belongs to
the part. As a synonym such a spelling is welcome and remembers its tuning, so the import
assistant knows that "Klarinette in B" means the clarinet in B.
"""

import uuid
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from typing import Annotated

from fastapi import Depends, HTTPException, status
from sqlalchemy import Select, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from tutti.api.errors import ApiError, refused_field
from tutti.db import DbSession
from tutti.groups.accounts import accounts_visible
from tutti.i18n import N_, _
from tutti.input_limits import check_text
from tutti.models import Instrument, InstrumentSection, InstrumentSynonym
from tutti.parts import split_tuned_name

# Marked with N_ and translated where raised: the texts are module constants
INSTRUMENT_EXISTS = N_("Dieses Instrument gibt es schon.")
INSTRUMENT_IN_USE = N_("Dieses Instrument wird noch verwendet.")
INSTRUMENTS_BY_APP_ADMIN = N_("Die Instrumentenliste pflegt der App-Admin.")
ORDER_UNKNOWN = N_("Die Reihenfolge nennt ein Instrument, das es nicht gibt.")
SYNONYM_TAKEN = N_("Dieses Synonym ist schon vergeben.")
TUNED_NAME = N_(
    "Die Stimmung gehört zur Stimme, nicht zum Instrument. Lege „{name}“ an und gib die Stimmung "
    "„{tuning}“ bei den Stimmen an."
)


def _taken(field: str, message: str) -> ApiError:
    """Refuses a name or a spelling that exists already.

    :param field: Field of the request with it.
    :param message: One of the texts above.
    :return: The 409 to raise.
    """
    text = _(message)
    return ApiError(status.HTTP_409_CONFLICT, "already_exists", text, fields=[(field, text)])


def _refuse_tuned_name(name: str) -> None:
    """Refuses an instrument name that carries a tuning ("Klarinette in B").

    :param name: Wanted name.
    :raises HTTPException: 422 naming the instrument and tuning to use instead.
    """
    split = split_tuned_name(name)
    if split is not None:
        raise refused_field("name", _(TUNED_NAME).format(name=split[0], tuning=split[1]))


def get_instrument(instrument_id: uuid.UUID, db: DbSession) -> Instrument:
    """Loads the instrument of the path; instruments are shared by all groups.

    :param instrument_id: Id from the path.
    :param db: Database session of the request.
    :return: The instrument.
    :raises HTTPException: 404 when it does not exist.
    """
    instrument = db.get(Instrument, instrument_id)
    if instrument is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND)
    return instrument


def get_synonym(
    instrument_id: uuid.UUID, synonym_id: uuid.UUID, db: DbSession
) -> InstrumentSynonym:
    """Loads the synonym of the path, restricted to the instrument of the path.

    :param instrument_id: Id of the instrument from the path.
    :param synonym_id: Id of the synonym from the path.
    :param db: Database session of the request.
    :return: The synonym.
    :raises HTTPException: 404 when it belongs to another instrument.
    """
    synonym = db.get(InstrumentSynonym, synonym_id)
    if synonym is None or synonym.instrument_id != instrument_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND)
    return synonym


InstrumentByPath = Annotated[Instrument, Depends(get_instrument)]
SynonymByPath = Annotated[InstrumentSynonym, Depends(get_synonym)]


def refuse_shared_list(db: Session) -> None:
    """Lets only the app admin change the shared instrument list once accounts are visible.

    The list belongs to every account of the installation, so with several of them a group may
    only add synonyms of its own (web and API alike).

    :param db: Database session.
    :raises HTTPException: 403 when the installation has several accounts.
    """
    if accounts_visible(db):
        raise HTTPException(status.HTTP_403_FORBIDDEN, _(INSTRUMENTS_BY_APP_ADMIN))


def visible_synonyms(
    instrument: Instrument, account_id: uuid.UUID | None
) -> list[InstrumentSynonym]:
    """Picks the synonyms of an instrument that count for one account.

    A group sees the standard synonyms and those of its own account, never those of another
    account; the app admin (``account_id`` ``None``) sees only the standard ones.

    :param instrument: The instrument, its synonyms loaded.
    :param account_id: Account of the group, ``None`` for the app administration.
    :return: The synonyms in the order of the relationship (alphabetical).
    """
    return [item for item in instrument.synonyms if item.account_id in (None, account_id)]


def list_instruments(db: Session) -> Sequence[Instrument]:
    """Lists all instruments with their synonyms in score order.

    :param db: Database session.
    :return: Instruments ordered by ``sort_order``.
    """
    return db.scalars(
        select(Instrument)
        .options(selectinload(Instrument.synonyms))
        .order_by(Instrument.sort_order)
    ).all()


@contextmanager
def commit_or_reject(db: Session, refused: ApiError) -> Iterator[None]:
    """Applies the changes made in the block and commits, turning a violated constraint into a 409.

    The block runs inside a savepoint, so a refusal undoes only these changes. A full rollback
    would expire every object of the session, and rendering the error page would then reload the
    user on a detached instance and fail with a 500. The changes must be made inside the block:
    opening a savepoint flushes what is pending, and a failure there could not be undone.

    :param db: Database session.
    :param refused: What to raise when the database refuses the change.
    :raises ApiError: ``refused``; the outer transaction stays usable.
    """
    try:
        with db.begin_nested():
            yield
    except IntegrityError as error:
        raise refused from error
    db.commit()


def _spelling_in_use(db: Session, text: str) -> bool:
    """Tells whether a text is already a synonym of any account or of the operator.

    An instrument name must not equal a synonym, or recognition could not tell them apart. The
    refusal stays neutral and does not say whose synonym it is.

    :param db: Database session.
    :param text: Proposed instrument name.
    :return: ``True`` when some synonym has this spelling, regardless of case.
    """
    return (
        db.scalar(
            select(InstrumentSynonym.id)
            .where(func.lower(InstrumentSynonym.synonym) == text.strip().lower())
            .limit(1)
        )
        is not None
    )


def add_instrument(
    db: Session,
    name: str,
    section: InstrumentSection = InstrumentSection.SONSTIGES,
    after: str = "",
) -> Instrument:
    """Adds an instrument at a place of the list (#904).

    :param db: Database session.
    :param name: Name of the instrument.
    :param section: Register section of the new instrument.
    :param after: Where it goes: empty for after the last instrument of the same section (at the
        end when the section is still empty), ``start`` for the top, otherwise the id of the
        instrument it follows.
    :return: The new instrument.
    :raises HTTPException: 409 when the name exists already, 422 when it carries a tuning, 404 when
        the instrument it should follow does not exist.
    :raises InputLimitError: When the name is too long.
    """
    check_text("name", _("Name"), name)
    _refuse_tuned_name(name)
    if _spelling_in_use(db, name):
        raise _taken("name", INSTRUMENT_EXISTS)
    ordered = list(
        db.scalars(
            select(Instrument).order_by(Instrument.sort_order, Instrument.name).with_for_update()
        )
    )
    new = Instrument(name=name.strip(), sort_order=0, section=section)
    if after == "start":
        position = 0
    elif after:
        try:
            follows = uuid.UUID(after)
        except ValueError:
            raise HTTPException(status.HTTP_404_NOT_FOUND) from None
        index = next((i for i, item in enumerate(ordered) if item.id == follows), None)
        if index is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND)
        position = index + 1
    else:
        same = [i for i, item in enumerate(ordered) if item.section == section]
        position = same[-1] + 1 if same else len(ordered)
    with commit_or_reject(db, _taken("name", INSTRUMENT_EXISTS)):
        ordered.insert(position, new)
        db.add(new)
        _renumber(ordered)
    return new


def _locked_instruments() -> Select[tuple[Instrument]]:
    """Builds the query for the whole list in score order, locking the rows.

    The lock keeps two concurrent reorders or inserts from renumbering the same rows (#904).

    :return: Select of all instruments ordered by ``sort_order`` and name, ``FOR UPDATE``.
    """
    return select(Instrument).order_by(Instrument.sort_order, Instrument.name).with_for_update()


def _renumber(ordered: Sequence[Instrument]) -> None:
    """Gives the instruments ``sort_order`` 10, 20, 30 ... in the given order.

    :param ordered: All instruments in their new order.
    """
    for position, item in enumerate(ordered, start=1):
        item.sort_order = position * 10


def reorder_instruments(db: Session, ids: Sequence[uuid.UUID]) -> None:
    """Saves a new order of the list in one transaction (#904).

    The instruments named come first in that order; instruments missing from ``ids`` (added in
    the meantime by someone else) keep their relative order behind them.

    :param db: Database session.
    :param ids: Instrument ids in the wanted order.
    :raises HTTPException: 422 when an id names no instrument or is given twice.
    """
    current = list(
        db.scalars(
            select(Instrument).order_by(Instrument.sort_order, Instrument.name).with_for_update()
        )
    )
    by_id = {item.id: item for item in current}
    for place, item_id in enumerate(ids):
        if item_id not in by_id or item_id in ids[:place]:
            raise refused_field(f"ids.{place}", _(ORDER_UNKNOWN))
    named = set(ids)
    _renumber([by_id[item_id] for item_id in ids] + [i for i in current if i.id not in named])
    db.commit()


def move_instrument(db: Session, instrument: Instrument, direction: str) -> None:
    """Moves an instrument one place up or down; the first and last stay where they are.

    :param db: Database session.
    :param instrument: Instrument to move.
    :param direction: ``up`` or ``down``.
    :raises HTTPException: 422 for any other direction.
    """
    if direction not in ("up", "down"):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT)
    ordered = list(
        db.scalars(
            select(Instrument).order_by(Instrument.sort_order, Instrument.name).with_for_update()
        )
    )
    index = ordered.index(instrument)
    target = index - 1 if direction == "up" else index + 1
    if 0 <= target < len(ordered):
        ordered[index], ordered[target] = ordered[target], ordered[index]
    _renumber(ordered)
    db.commit()


def update_instrument(db: Session, instrument: Instrument, section: InstrumentSection) -> None:
    """Changes the register section of an instrument.

    :param db: Database session.
    :param instrument: Instrument to change.
    :param section: New register section.
    """
    instrument.section = section
    db.commit()


def add_synonym(
    db: Session, instrument: Instrument, synonym: str, account_id: uuid.UUID | None
) -> None:
    """Adds a synonym to an instrument, for one account or as a standard synonym.

    A spelling must not clash with an instrument name or with a synonym that counts in the same
    place: the standard synonyms count everywhere, the ones of an account only there. Otherwise
    one spelling could name two instruments.

    :param db: Database session.
    :param instrument: Instrument the synonym belongs to.
    :param synonym: New spelling.
    :param account_id: Account the synonym is for, ``None`` for a standard synonym (app admin).
    :raises HTTPException: 409 when the spelling is taken, regardless of case.
    :raises InputLimitError: When it is too long.
    """
    text = synonym.strip()
    check_text("synonym", _("Synonym"), text)
    # A standard synonym counts in every account, so it must not equal any spelling that exists
    # anywhere; the refusal does not say whose spelling it is
    conditions = [func.lower(InstrumentSynonym.synonym) == text.lower()]
    if account_id is not None:
        conditions.append(
            or_(InstrumentSynonym.account_id.is_(None), InstrumentSynonym.account_id == account_id)
        )
    taken = db.scalar(select(InstrumentSynonym.id).where(*conditions).limit(1))
    name_clash = db.scalar(select(Instrument.id).where(func.lower(Instrument.name) == text.lower()))
    if taken is not None or name_clash is not None:
        raise _taken("synonym", SYNONYM_TAKEN)
    split = split_tuned_name(text)
    with commit_or_reject(db, _taken("synonym", SYNONYM_TAKEN)):
        db.add(
            InstrumentSynonym(
                instrument_id=instrument.id,
                synonym=text,
                account_id=account_id,
                tuning=split[1] if split else None,
            )
        )


def rename_instrument(db: Session, instrument: Instrument, name: str) -> None:
    """Renames an instrument for all groups.

    :param db: Database session.
    :param instrument: Instrument to rename.
    :param name: New name.
    :raises HTTPException: 409 when the name exists already, 422 when it carries a tuning.
    :raises InputLimitError: When the new name is too long.
    """
    check_text("name", _("Name"), name, stored=instrument.name)
    _refuse_tuned_name(name)
    if name.strip().lower() != instrument.name.lower() and _spelling_in_use(db, name):
        raise _taken("name", INSTRUMENT_EXISTS)
    with commit_or_reject(db, _taken("name", INSTRUMENT_EXISTS)):
        instrument.name = name.strip()


def delete_instrument(db: Session, instrument: Instrument) -> None:
    """Deletes an instrument that no file or member uses.

    :param db: Database session.
    :param instrument: Instrument to delete.
    :raises HTTPException: 409 when the instrument is still in use.
    """
    in_use = ApiError(status.HTTP_409_CONFLICT, "in_use", _(INSTRUMENT_IN_USE))
    with commit_or_reject(db, in_use):
        db.delete(instrument)


def delete_synonym(db: Session, synonym: InstrumentSynonym) -> None:
    """Deletes a synonym.

    :param db: Database session.
    :param synonym: Synonym to delete.
    """
    db.delete(synonym)
    db.commit()
