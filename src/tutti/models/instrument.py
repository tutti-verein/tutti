# SPDX-License-Identifier: AGPL-3.0-or-later
"""Shared instrument list and the synonyms used to recognize file names.

An instrument has no tuning: "Klarinette", not "Klarinette in B". The tuning belongs to the part
(#282, ``tutti.parts``); a synonym may imply one ("Eb Clarinet" is a clarinet in Es).
"""

import uuid
from enum import StrEnum

from sqlalchemy import ForeignKey, Index, String, text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from tutti.models.base import Base, string_enum


class InstrumentSection(StrEnum):
    """Register section an instrument belongs to (#904), in the order a score lists them."""

    PARTITUR = "partitur"
    HOLZ = "holz"
    BLECH = "blech"
    SCHLAGWERK = "schlagwerk"
    SONSTIGES = "sonstiges"


class Instrument(Base):
    """Instrument, ``sort_order`` follows the usual order of a score.

    ``section`` groups the instruments into registers (woodwinds, brass, ...) so long lineups
    can be shown in sections (#904).
    """

    __tablename__ = "instruments"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(unique=True)
    sort_order: Mapped[int]
    is_score: Mapped[bool] = mapped_column(default=False)
    section: Mapped[InstrumentSection] = mapped_column(
        string_enum(InstrumentSection), default=InstrumentSection.SONSTIGES
    )

    synonyms: Mapped[list["InstrumentSynonym"]] = relationship(
        back_populates="instrument",
        cascade="all, delete-orphan",
        order_by="InstrumentSynonym.synonym",
    )


class InstrumentSynonym(Base):
    """Alternative spelling of an instrument, unique regardless of case.

    A synonym without ``account_id`` is one of the operator's standard synonyms and counts for
    every account. A synonym with an account counts only there, so one customer cannot change how
    the parts of another are recognised. Within its scope a spelling exists once.
    """

    __tablename__ = "instrument_synonyms"
    __table_args__ = (
        Index(
            "uq_instrument_synonyms_standard_synonym",
            text("lower(synonym)"),
            unique=True,
            postgresql_where=text("account_id IS NULL"),
        ),
        Index(
            "uq_instrument_synonyms_account_synonym",
            "account_id",
            text("lower(synonym)"),
            unique=True,
            postgresql_where=text("account_id IS NOT NULL"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    instrument_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("instruments.id", ondelete="CASCADE")
    )
    account_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("accounts.id", ondelete="CASCADE")
    )
    synonym: Mapped[str]
    # Tuning the spelling implies, e.g. "Es" for "Es-Klarinette" (#282); empty for none
    tuning: Mapped[str | None] = mapped_column(String(20))

    instrument: Mapped[Instrument] = relationship(back_populates="synonyms")
