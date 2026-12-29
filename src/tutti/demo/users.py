# SPDX-License-Identifier: AGPL-3.0-or-later
"""The demo users: one per typical role, members of all seeded groups (#256).

They sign in without the IdP (``routes.py``), so they never are app admins: an admin could delete
the demo groups for everybody until the next reset. Their subjects start with ``demo:``, which no
IdP hands out, so they cannot be mistaken for real accounts. Each plays an instrument of the
demo lineups, so "Meine Mappe" shows their parts; only the newcomer has none yet and is led to the
profile by the onboarding (#534), as a member after their first login would be.
"""

from dataclasses import dataclass

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from tutti.groups.roles import set_standard_role, standard_role
from tutti.i18n import _l
from tutti.models import (
    Group,
    Instrument,
    MemberInstrument,
    Membership,
    OnboardingState,
    Role,
    User,
)

SUBJECT_PREFIX = "demo:"
# Group that keeps the books of the friends' association (#1390, ``seed/foerderverein.py``)
FRIENDS_SLUG = "foerderverein"
# Any fixed number, taken while the demo users are repaired
LOCK_ID = 0x7475_7474_6975_7372


@dataclass(frozen=True)
class DemoUser:
    """A demo user.

    :param key: Stable key, used in the form, the API and the subject (``demo:<key>``).
    :param name: Invented display name.
    :param label: German name of the role for the choice.
    :param description: One line on what the user may do.
    :param level: Level in each group (Mitglied or Notenwart).
    :param extra_roles: Keys of further standard roles (``board``, ``inventar``).
    :param instrument: Instrument, tuning and part a new membership gets, ``None`` for none.
    :param newcomer: Starts with the onboarding of a first login (#534) instead of a set-up profile.
    """

    key: str
    name: str
    label: str
    description: str
    level: Role
    extra_roles: tuple[str, ...] = ()
    instrument: tuple[str, str | None, str | None] | None = None
    newcomer: bool = False

    @property
    def subject(self) -> str:
        """Builds the subject of the user, as an IdP would send it.

        :return: ``demo:<key>``.
        """
        return f"{SUBJECT_PREFIX}{self.key}"


DEMO_USERS = (
    DemoUser(
        "vorstand",
        "Vera Vorstand",
        _l("Vorstand"),
        _l("Darf alles in der Gruppe: Mitglieder, Rollen, Einstellungen, Noten und Inventar."),
        Role.EDITOR,
        ("board", "inventar"),
        ("Tenorhorn", "B", "1"),
    ),
    DemoUser(
        "notenwart",
        "Nils Notenwart",
        _l("Notenwart"),
        _l("Pflegt Noten und Setlists, importiert PDFs und verleiht Notensätze."),
        Role.EDITOR,
        instrument=("Tuba", None, None),
    ),
    DemoUser(
        "inventarwart",
        "Ina Inventarwart",
        _l("Inventarwart"),
        _l("Pflegt das Inventar: Instrumente, Bekleidung und Ausrüstung."),
        Role.MEMBER,
        ("inventar",),
        ("Schlagwerk", None, None),
    ),
    DemoUser(
        "mitglied",
        "Max Mitglied",
        _l("Mitglied"),
        _l("Sieht Noten und Setlists und lädt seine Stimmen herunter."),
        Role.MEMBER,
        instrument=("Posaune", None, "1"),
    ),
    DemoUser(
        "neu",
        "Nora Neu",
        _l("Neues Mitglied"),
        _l("Ist gerade dazugekommen: Tutti führt sie zum Profil, wo sie ihre Instrumente wählt."),
        Role.MEMBER,
        newcomer=True,
    ),
)
USERS_BY_KEY = {user.key: user for user in DEMO_USERS}


def add_instrument(db: Session, membership: Membership, demo: DemoUser) -> None:
    """Gives a new membership of a demo user its instrument, if the instrument list has it.

    Only new memberships get one; an instrument a visitor changed stays until the next reset.

    :param db: Database session, the caller commits.
    :param membership: The new membership, not yet flushed.
    :param demo: The demo user.
    """
    if demo.instrument is None:
        return
    name, tuning, part = demo.instrument
    instrument = db.scalar(select(Instrument).where(Instrument.name == name))
    if instrument is not None:
        membership.instruments.append(
            MemberInstrument(instrument_id=instrument.id, tuning=tuning, part=part)
        )


def ensure_demo_users(db: Session) -> list[User]:
    """Creates the demo users and gives them their membership and roles in the groups.

    Runs at every demo login, so a visitor who left a group, removed another demo user or took
    a role away cannot spoil the demo until the next reset: missing memberships come back, the
    level and the further standard roles are set again. Roles a visitor added stay.

    :param db: Database session, the caller commits.
    :return: The users in the order of ``DEMO_USERS``.
    """
    # Two logins at once would otherwise both add the same membership
    db.execute(select(func.pg_advisory_xact_lock(LOCK_ID)))
    groups = list(db.scalars(select(Group).order_by(Group.slug)))
    users = []
    for demo in DEMO_USERS:
        user = db.scalar(select(User).where(User.oidc_subject == demo.subject))
        if user is None:
            user = User(
                oidc_subject=demo.subject,
                display_name=demo.name,
                is_admin=False,
                onboarding=OnboardingState.WELCOME if demo.newcomer else OnboardingState.DONE,
            )
            db.add(user)
            db.flush()
        # A demo user is never an app admin, even if an IdP token with its subject said so
        user.is_admin = False
        for group in groups:
            # That group is for the board only
            if group.slug == FRIENDS_SLUG and "board" not in demo.extra_roles:
                continue
            membership = db.scalar(
                select(Membership).where(
                    Membership.user_id == user.id, Membership.group_id == group.id
                )
            )
            if membership is None:
                membership = Membership(user_id=user.id, group_id=group.id)
                db.add(membership)
                add_instrument(db, membership, demo)
            set_standard_role(db, membership, demo.level)
            for key in demo.extra_roles:
                role = standard_role(db, group.id, key)
                if role not in membership.roles:
                    membership.roles.append(role)
        users.append(user)
    db.flush()
    return users
