# SPDX-License-Identifier: AGPL-3.0-or-later
"""Onboarding of new members (#534): after the first login Tutti leads them to their profile.

The state lives on the user (``User.onboarding``), so web and apps show the same. A new user
starts with ``welcome`` (set in ``tutti.auth.oidc.apply_claims``) and sees a welcome note in their
groups; "Später" turns it into a quiet hint (``open``), "Überspringen" ends it (``skipped``), and
it is ``done`` once every step is. The only step so far is choosing the own instruments; a step
counts as done in every group once it is done in one. Nothing here ever blocks a page.
"""

from dataclasses import dataclass
from typing import TYPE_CHECKING

from sqlalchemy import exists, select
from sqlalchemy.orm import Session, object_session

from tutti.i18n import _l
from tutti.models import MemberInstrument, Membership, OnboardingState, User

if TYPE_CHECKING:
    from tutti.access import GroupContext

# States in which the onboarding still shows something
ACTIVE_STATES = frozenset({OnboardingState.WELCOME, OnboardingState.OPEN})
# States a user (web or app) may set; ``welcome`` only comes from the first login
CHOSEN_STATES = (OnboardingState.OPEN, OnboardingState.DONE, OnboardingState.SKIPPED)


@dataclass(frozen=True)
class OnboardingStep:
    """One step of setting up the profile.

    :param key: Stable identifier, also in the API.
    :param label: German name in the interface.
    """

    key: str
    label: str


# Steps in their order (decision of 05.12.2026 in #534: only the instruments)
STEPS = (OnboardingStep("instruments", _l("Instrumente wählen")),)


@dataclass(frozen=True)
class OnboardingStatus:
    """Where a user stands with the onboarding.

    :param state: Stored state.
    :param done_steps: Keys of the steps that are done.
    """

    state: OnboardingState
    done_steps: frozenset[str]

    @property
    def steps(self) -> list[tuple[OnboardingStep, bool]]:
        """Lists every step with whether it is done.

        :return: Pairs of step and done flag, in the order of ``STEPS``.
        """
        return [(step, step.key in self.done_steps) for step in STEPS]

    @property
    def done_count(self) -> int:
        """Counts the steps that are done.

        :return: Number of done steps.
        """
        return sum(1 for _, done in self.steps if done)

    @property
    def complete(self) -> bool:
        """Tells whether every step is done.

        :return: ``True`` when nothing is left to do.
        """
        return self.done_count == len(STEPS)

    @property
    def active(self) -> bool:
        """Tells whether the onboarding still runs, even with every step done.

        :return: ``True`` for ``welcome`` and ``open``.
        """
        return self.state in ACTIVE_STATES

    @property
    def pending(self) -> bool:
        """Tells whether the web or the app should still point to the profile.

        :return: ``True`` while the onboarding runs and a step is open.
        """
        return self.active and not self.complete


def done_steps(db: Session, user: User) -> frozenset[str]:
    """Finds the steps the user has done, in any of their groups.

    :param db: Database session.
    :param user: The user.
    :return: Keys of the done steps.
    """
    has_instruments = db.scalar(
        select(
            exists()
            .where(MemberInstrument.membership_id == Membership.id)
            .where(Membership.user_id == user.id)
        )
    )
    return frozenset({"instruments"} if has_instruments else set())


def onboarding_status(db: Session, user: User) -> OnboardingStatus:
    """Describes where the user stands; users outside the onboarding cost no query.

    :param db: Database session.
    :param user: The user.
    :return: The status.
    """
    if user.onboarding not in ACTIVE_STATES:
        return OnboardingStatus(user.onboarding, frozenset())
    return OnboardingStatus(user.onboarding, done_steps(db, user))


def onboarding_hint(ctx: "GroupContext") -> OnboardingStatus | None:
    """Decides whether a page of the group shows the note leading to the profile.

    Only members get it, the profile with the instruments needs a membership; an app admin who
    opens a foreign group sees nothing.

    :param ctx: Group context of the page.
    :return: The status while a step is open, else ``None``.
    """
    if not ctx.is_member or ctx.user.onboarding not in ACTIVE_STATES:
        return None
    db = object_session(ctx.user)
    if db is None:
        return None
    status = onboarding_status(db, ctx.user)
    return status if status.pending else None


def finish_if_complete(db: Session, user: User) -> bool:
    """Ends a running onboarding once every step is done; the caller commits.

    :param db: Database session.
    :param user: The user, after the change that may have done a step.
    :return: ``True`` when the onboarding ended just now.
    """
    if user.onboarding not in ACTIVE_STATES:
        return False
    if not onboarding_status(db, user).complete:
        return False
    user.onboarding = OnboardingState.DONE
    return True


def choose_state(user: User, state: OnboardingState) -> None:
    """Stores what the user chose: later, done or skipped; the caller commits.

    A finished onboarding (``done``, ``skipped``) stays finished when an app sends ``open`` late,
    so a hint that is gone never comes back.

    :param user: The user.
    :param state: ``open``, ``done`` or ``skipped``.
    :raises ValueError: for ``welcome``, which only the first login sets.
    """
    if state not in CHOSEN_STATES:
        raise ValueError(f"Onboarding state {state!r} cannot be chosen")
    if state == OnboardingState.OPEN and user.onboarding not in ACTIVE_STATES:
        return
    user.onboarding = state
