# SPDX-License-Identifier: AGPL-3.0-or-later
"""Personal settings of a user: accent, color mode, language, start group and own instruments.

The settings belong to the ``User`` (or, for the own instruments, to the membership) and hold on
every device. The web routes and the API (``PATCH /api/v1/me`` and the profile routes of a group)
call the same functions here, so both validate alike (#922).

The cookies of color mode and language stay for pages without a login (login page, share links,
demo) and as a bridge: ``adopt_device_choices`` copies a cookie value into an empty setting at the
login, so a choice made before the first login is not lost.

None of the functions commits except ``add_own_instrument``, which has to (the unique key decides
whether the entry exists); the caller commits the others.
"""

import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Literal

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from tutti.i18n import LANGUAGE_COOKIE, SUPPORTED, _
from tutti.models import Group, Instrument, MemberInstrument, Membership, User
from tutti.onboarding import finish_if_complete
from tutti.palette import ACCENTS
from tutti.parts import clean_part, clean_tuning

COLOR_MODE_COOKIE = "tutti_color_mode"
COLOR_MODES = ("light", "dark", "system")
DEFAULT_COLOR_MODE = "system"
ColorMode = Literal["light", "dark", "system"]
LanguageChoice = Literal["de", "en"]


class InvalidPreferenceError(ValueError):
    """Raised for a value that is not a valid choice; the message is shown to the user."""

    def __init__(self, message: str, field: str) -> None:
        """Stores the message and the field.

        :param message: Text for the user, translated.
        :param field: Name of the setting.
        """
        super().__init__(message)
        self.field = field


class UnknownInstrumentError(LookupError):
    """Raised when an instrument id names no instrument."""


def set_accent(user: User, accent: str) -> None:
    """Stores the accent of the interface.

    :param user: The user.
    :param accent: Key of an accent of the palette.
    :raises InvalidPreferenceError: When the key is not in the palette.
    """
    if accent not in {entry.key for entry in ACCENTS}:
        raise InvalidPreferenceError(_("Diese Farbe gibt es nicht."), "accent")
    user.accent = accent


def set_color_mode(user: User, mode: str | None) -> None:
    """Stores the color mode; ``None`` takes the choice back, the cookie of the device decides.

    :param user: The user.
    :param mode: ``light``, ``dark``, ``system`` or ``None``.
    :raises InvalidPreferenceError: For any other value.
    """
    if mode is not None and mode not in COLOR_MODES:
        raise InvalidPreferenceError(_("Diesen Farbmodus gibt es nicht."), "color_mode")
    user.color_mode = mode


def set_language(user: User, language: str | None) -> None:
    """Stores the language of the web pages; ``None`` lets the browser decide again.

    :param user: The user.
    :param language: A supported language code, or ``None``.
    :raises InvalidPreferenceError: For an unsupported language.
    """
    if language is not None and language not in SUPPORTED:
        raise InvalidPreferenceError(_("Diese Sprache gibt es nicht."), "language")
    user.language = language


def adopt_device_choices(user: User, cookies: Mapping[str, str]) -> bool:
    """Copies the color mode and language of the device into settings the user has not made yet.

    Runs at the login. A choice the user already has wins, an unknown cookie value is ignored.

    :param user: The user who just logged in.
    :param cookies: Cookies of the login request.
    :return: ``True`` when something was taken over, so the caller commits.
    """
    changed = False
    mode = cookies.get(COLOR_MODE_COOKIE)
    if user.color_mode is None and mode in COLOR_MODES:
        user.color_mode = mode
        changed = True
    language = cookies.get(LANGUAGE_COOKIE)
    if user.language is None and language in SUPPORTED:
        user.language = language
        changed = True
    return changed


def set_start_group(user: User, group: Group, start: bool) -> bool:
    """Makes a group the start group of the user, or takes that back (#255).

    :param user: The user; the caller has checked that they may see the group.
    :param group: The group.
    :param start: ``True`` opens this group at the start, ``False`` the list again; taking back
        only matters while this group is the start group.
    :return: ``True`` when this group is the start group afterwards.
    """
    if start:
        user.default_group_id = group.id
    elif user.default_group_id == group.id:
        user.default_group_id = None
    return user.default_group_id == group.id


@dataclass(frozen=True)
class OwnInstrumentAdded:
    """Result of ``add_own_instrument``."""

    entry: MemberInstrument
    created: bool  # False when the member had the entry already
    onboarding_finished: bool  # True when this entry completed the onboarding of the user


def add_own_instrument(
    db: Session,
    user: User,
    membership: Membership,
    instrument_id: uuid.UUID,
    tuning: str | None,
    part: str | None,
) -> OwnInstrumentAdded:
    """Adds an instrument to the own profile in this group; an existing entry is kept.

    Tuning and part only apply to real instruments, not to the score. The instrument is a step of
    the onboarding (#534); with it the profile can be complete. Commits.

    :param db: Database session.
    :param user: The user the membership belongs to, for the onboarding.
    :param membership: The own membership in the group.
    :param instrument_id: Id of the instrument.
    :param tuning: Tuning ("B"), empty for every tuning.
    :param part: Part designation ("2", "Solo"), empty for all parts.
    :return: The entry and what happened.
    :raises UnknownInstrumentError: When the instrument does not exist.
    """
    instrument = db.get(Instrument, instrument_id)
    if instrument is None:
        raise UnknownInstrumentError(str(instrument_id))
    is_part = not instrument.is_score
    tuning = clean_tuning(tuning) if is_part else None
    part = clean_part(part) if is_part else None

    def stored() -> MemberInstrument | None:
        """Looks up the entry with the same instrument, tuning and part (empty equals empty)."""
        return db.scalar(
            select(MemberInstrument).where(
                MemberInstrument.membership_id == membership.id,
                MemberInstrument.instrument_id == instrument.id,
                MemberInstrument.tuning.is_not_distinct_from(tuning),
                MemberInstrument.part.is_not_distinct_from(part),
            )
        )

    entry = stored()
    created = entry is None
    if entry is None:
        entry = MemberInstrument(
            membership_id=membership.id, instrument_id=instrument.id, tuning=tuning, part=part
        )
        db.add(entry)
        try:
            db.flush()
        except IntegrityError:
            # A parallel request added it, which is the state the member asked for
            db.rollback()
            entry = stored()
            created = False
            assert entry is not None
    finished = finish_if_complete(db, user)
    db.commit()
    return OwnInstrumentAdded(entry=entry, created=created, onboarding_finished=finished)


def remove_own_instrument(db: Session, entry: MemberInstrument) -> None:
    """Removes an instrument from the own profile; the caller commits.

    :param db: Database session.
    :param entry: The entry, already checked to belong to the own membership.
    """
    db.delete(entry)
