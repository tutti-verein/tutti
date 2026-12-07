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
from collections.abc import Sequence
from typing import Annotated

from fastapi import Depends, HTTPException, status
from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from tutti.db import DbSession
from tutti.i18n import N_, _
from tutti.models import Instrument, InstrumentSynonym
from tutti.parts import split_tuned_name

# Marked with N_ and translated where raised: the texts are module constants
INSTRUMENT_EXISTS = N_("Dieses Instrument gibt es schon.")
INSTRUMENT_IN_USE = N_("Dieses Instrument wird noch verwendet.")
SYNONYM_TAKEN = N_("Dieses Synonym ist schon vergeben.")
TUNED_NAME = N_(
    "Die Stimmung gehört zur Stimme, nicht zum Instrument. Lege „{name}“ an und gib die Stimmung "
    "„{tuning}“ bei den Stimmen an."
)


def _refuse_tuned_name(name: str) -> None:
    """Refuses an instrument name that carries a tuning ("Klarinette in B").

    :param name: Wanted name.
    :raises HTTPException: 400 naming the instrument and tuning to use instead.
    """
    split = split_tuned_name(name)
    if split is not None:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST, _(TUNED_NAME).format(name=split[0], tuning=split[1])
        )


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


def commit_or_reject(db: Session, message: str) -> None:
    """Commits and turns a violated unique or foreign key constraint into a 400.

    :param db: Database session with pending changes.
    :param message: Text of the error page when the database refuses the change.
    :raises HTTPException: 400 with the message after a rollback.
    """
    try:
        db.commit()
    except IntegrityError as error:
        db.rollback()
        raise HTTPException(status.HTTP_400_BAD_REQUEST, _(message)) from error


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


def add_instrument(db: Session, name: str) -> None:
    """Adds an instrument at the end of the list.

    :param db: Database session.
    :param name: Name of the instrument.
    :raises HTTPException: 400 when the name already exists or carries a tuning.
    """
    _refuse_tuned_name(name)
    if _spelling_in_use(db, name):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, _(INSTRUMENT_EXISTS))
    highest_sort_order = db.scalar(select(func.max(Instrument.sort_order))) or 0
    db.add(Instrument(name=name.strip(), sort_order=highest_sort_order + 10))
    commit_or_reject(db, INSTRUMENT_EXISTS)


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
    :raises HTTPException: 400 when the spelling is taken, regardless of case.
    """
    text = synonym.strip()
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
        raise HTTPException(status.HTTP_400_BAD_REQUEST, _(SYNONYM_TAKEN))
    split = split_tuned_name(text)
    db.add(
        InstrumentSynonym(
            instrument_id=instrument.id,
            synonym=text,
            account_id=account_id,
            tuning=split[1] if split else None,
        )
    )
    commit_or_reject(db, SYNONYM_TAKEN)


def rename_instrument(db: Session, instrument: Instrument, name: str) -> None:
    """Renames an instrument for all groups.

    :param db: Database session.
    :param instrument: Instrument to rename.
    :param name: New name.
    :raises HTTPException: 400 when the name already exists or carries a tuning.
    """
    _refuse_tuned_name(name)
    if name.strip().lower() != instrument.name.lower() and _spelling_in_use(db, name):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, _(INSTRUMENT_EXISTS))
    instrument.name = name.strip()
    commit_or_reject(db, INSTRUMENT_EXISTS)


def delete_instrument(db: Session, instrument: Instrument) -> None:
    """Deletes an instrument that no file or member uses.

    :param db: Database session.
    :param instrument: Instrument to delete.
    :raises HTTPException: 400 when the instrument is still in use.
    """
    db.delete(instrument)
    commit_or_reject(db, INSTRUMENT_IN_USE)


def delete_synonym(db: Session, synonym: InstrumentSynonym) -> None:
    """Deletes a synonym.

    :param db: Database session.
    :param synonym: Synonym to delete.
    """
    db.delete(synonym)
    db.commit()
