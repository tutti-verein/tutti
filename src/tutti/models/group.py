# SPDX-License-Identifier: AGPL-3.0-or-later
"""Models for groups and their members."""

import uuid
from datetime import date, datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import (
    BigInteger,
    Column,
    ColumnElement,
    Date,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    String,
    Table,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.ext.hybrid import hybrid_property
from sqlalchemy.orm import Mapped, mapped_column, relationship

from tutti.models.account import Account
from tutti.models.base import Base, string_enum, utc_now
from tutti.models.history import EventOrigin
from tutti.models.instrument import Instrument
from tutti.models.user import User
from tutti.parts import describe


# The rights of a role live in the database (GroupRole); these keys only name the two levels the
# OIDC sync assigns. The docstring is part of the API schema.
class Role(StrEnum):
    """Level of a user inside a group, ordered from most to least rights.

    The editor ("Notenwart") runs the score archive; further roles such as the board add their
    rights. App admin is no role in a group, it sits on ``User.is_admin`` and holds every right.
    """

    EDITOR = "editor"
    MEMBER = "member"


ASSIGNABLE_ROLES = (Role.MEMBER, Role.EDITOR)


class MembershipSource(StrEnum):
    """Where a membership comes from (#713).

    ``manual`` is taken in by the board (the way of every group without the module
    "Mitgliederverwaltung"), ``register`` is kept by the card index: it follows the running area
    periods of a linked person and ends with them. The sync never touches a manual membership.
    """

    MANUAL = "manual"
    REGISTER = "register"


class RoleSource(StrEnum):
    """Where a role of a membership comes from (#714).

    ``manual`` is given by the board by hand, ``register`` by a running function of the card
    index (``RegisterValue.role_id``): it goes away when the function ends. A role that is held
    both ways stays ``manual``.
    """

    MANUAL = "manual"
    REGISTER = "register"


class Group(Base):
    """Music group with its own archive, setlists and print design."""

    __tablename__ = "groups"
    __table_args__ = (
        # Both columns: a group never points to the books of another account
        ForeignKeyConstraint(
            ["accounting_books_id", "account_id"],
            ["accounting_books.id", "accounting_books.account_id"],
            ondelete="SET NULL (accounting_books_id)",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    slug: Mapped[str] = mapped_column(unique=True)
    name: Mapped[str]
    account_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("accounts.id"))
    # Further books of the account the group belongs to (#1389), empty for the main ones; ask
    # ``books_id`` for the books of a group
    accounting_books_id: Mapped[uuid.UUID | None] = mapped_column(index=True)
    logo_path: Mapped[str | None]
    # What the upload told about the logo (#743): the client file name (cleaned), the time and the
    # uploader; all empty for logos uploaded before and after the logo is removed
    logo_original_name: Mapped[str | None] = mapped_column(String(255))
    logo_uploaded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # use_alter keeps the table order free of the groups-users cycle (users.default_group_id), the
    # factory reset deletes tables in that order
    logo_uploaded_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey(
            "users.id",
            ondelete="SET NULL",
            use_alter=True,
            name="fk_groups_logo_uploaded_by_id_users",
        )
    )
    print_heading_font_path: Mapped[str | None]
    print_heading_font_name: Mapped[str | None]
    print_primary_color: Mapped[str] = mapped_column(default="#1c1917")
    print_accent_color: Mapped[str] = mapped_column(default="#b45309")
    print_font: Mapped[str] = mapped_column(default="serif")
    # Keys of the modules the group has switched on (see tutti.modules); keys that no module
    # claims any more are ignored. The database default covers groups created outside the app,
    # the app itself starts a new group with the default modules of the registry.
    enabled_modules: Mapped[list[str]] = mapped_column(
        ARRAY(String), server_default=text("'{noten}'")
    )
    # Order of the modules in sidebar, tiles, administration and statistics (#738): module
    # keys, first to last. NULL means the default order of the registry; modules missing from the
    # list (switched on later) follow at the end, keys no module claims are ignored.
    module_order: Mapped[list[str] | None] = mapped_column(ARRAY(String))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    # Last change number handed out for score sets and setlists of the group (offline sync of
    # the app). Raising it locks the row until commit, so changes commit in number order.
    change_seq: Mapped[int] = mapped_column(BigInteger, default=0, server_default=text("0"))
    # Change numbers up to here may have lost their deletion records; older cursors are refused
    change_floor: Mapped[int] = mapped_column(BigInteger, default=0, server_default=text("0"))
    # Raised by database triggers whenever a role, its permissions or the roles of a membership
    # change (migrations 0033, 0151). Cached permissions are keyed by it, so they cannot go stale.
    rights_version: Mapped[int] = mapped_column(BigInteger, default=0, server_default=text("0"))
    # Lines to sign on the loan slip (#420): a confirmation of receipt with lines for place and
    # date, recipient and issuer; off by default, the slip is then only for the recipient
    slip_signatures: Mapped[bool] = mapped_column(default=False, server_default=text("false"))
    # One more line for a parent or guardian; Tutti keeps no birth dates, so the line is printed
    # for every recipient once switched on, and only together with ``slip_signatures``
    slip_guardian_line: Mapped[bool] = mapped_column(default=False, server_default=text("false"))

    account: Mapped[Account] = relationship()
    logo_uploaded_by: Mapped[User | None] = relationship(foreign_keys=[logo_uploaded_by_id])
    slug_aliases: Mapped[list["GroupSlugAlias"]] = relationship(
        cascade="all, delete-orphan", passive_deletes=True
    )

    @hybrid_property
    def books_id(self) -> uuid.UUID:
        """Books the bookkeeping of the group goes into (``AccountingBooks``, #1388).

        :return: Id of the books: those the group is assigned to, else the main ones of the
            account, which carry its id.
        """
        return self.accounting_books_id or self.account_id

    @books_id.inplace.expression
    @classmethod
    def _books_id_expression(cls) -> ColumnElement[uuid.UUID]:
        """The same for queries.

        :return: The expression.
        """
        return func.coalesce(cls.accounting_books_id, cls.account_id)


class GroupSlugAlias(Base):
    """Former slug of a group (#830).

    Renaming a group keeps its old slug here, so ``/g/<old>/...`` can redirect to the current
    slug and the old name stays blocked for new groups. Slugs are unique across this table; the
    check against ``groups.slug`` happens in the application.
    """

    __tablename__ = "group_slug_aliases"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    group_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("groups.id", ondelete="CASCADE"), index=True
    )
    slug: Mapped[str] = mapped_column(unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class GroupRole(Base):
    """Named set of permissions inside one group.

    Standard roles carry a ``key`` (see ``Role``) and exist in every group, their permissions
    follow the catalog of the app. Roles without a key are the group's own.
    """

    __tablename__ = "roles"
    __table_args__ = (
        UniqueConstraint("group_id", "name", name="uq_roles_group_id_name"),
        UniqueConstraint("group_id", "key", name="uq_roles_group_id_key"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    group_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("groups.id", ondelete="CASCADE"))
    key: Mapped[str | None] = mapped_column(String(16))
    name: Mapped[str]

    permissions: Mapped[list["RolePermission"]] = relationship(
        cascade="all, delete-orphan", lazy="selectin"
    )

    @property
    def permission_keys(self) -> frozenset[str]:
        """Keys of the permissions of this role.

        :return: Permission keys such as ``noten.schreiben``.
        """
        return frozenset(entry.permission for entry in self.permissions)


class RolePermission(Base):
    """One permission granted by a role, named by a key such as ``noten.schreiben``."""

    __tablename__ = "role_permissions"

    role_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("roles.id", ondelete="CASCADE"), primary_key=True
    )
    permission: Mapped[str] = mapped_column(String(64), primary_key=True)


class RoleAuditEntry(Base):
    """Who changed which role or assignment when; shown to the owners of the group.

    ``actor_name`` is a copy, so the entry stays readable after the user is gone.
    """

    __tablename__ = "role_audit_log"
    __table_args__ = (Index("ix_role_audit_log_group_id_at", "group_id", "at"),)

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    group_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("groups.id", ondelete="CASCADE"))
    actor_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    actor_name: Mapped[str]
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    action: Mapped[str] = mapped_column(String(32))
    subject: Mapped[str]
    # German text of entries written before #586; read by ``role_admin.log_detail``
    detail: Mapped[str | None]
    # What changed as language-neutral values (role names, permission keys), so the page can
    # show it in the language of the reader without parsing a text (#586)
    detail_data: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    # Where the change was made, like the events of the history; empty for entries before #1458
    origin: Mapped[EventOrigin | None] = mapped_column(string_enum(EventOrigin))


# Roles a membership holds; the permissions of all of them add up. ``source`` is part of the row,
# not of the key (#714): the sync of the card index only adds and removes ``register`` rows, and
# the ORM relationship ``Membership.roles`` leaves rows it does not change as they are.
membership_roles = Table(
    "membership_roles",
    Base.metadata,
    Column("membership_id", ForeignKey("memberships.id", ondelete="CASCADE"), primary_key=True),
    Column("role_id", ForeignKey("roles.id", ondelete="CASCADE"), primary_key=True),
    Column(
        "source",
        string_enum(RoleSource),
        default=RoleSource.MANUAL,
        server_default="manual",
        nullable=False,
    ),
)


class Membership(Base):
    """Membership of a user in a group; the board or the app admin takes a signed-in user in.

    The IdP grants no memberships and no roles, it only decides who is app admin.
    """

    __tablename__ = "memberships"
    __table_args__ = (UniqueConstraint("user_id", "group_id"),)

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    group_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("groups.id", ondelete="CASCADE"))
    # Last day the member used the group, to the day; only this date is kept, not what they did
    last_seen_on: Mapped[date | None] = mapped_column(Date)
    # Personal layout of the tiles of the API (#672): ``{"tiles": {area key: [tile key…]},
    # "hidden": [tile key…]}``, ``NULL`` for the default order of the registry. The order of the
    # areas is fixed since #735; an old ``"areas"`` list is ignored.
    # JSONB on the membership because the setting belongs to one person in one group and only ever
    # travels as a whole; lists of stable keys, never labels or paths, so a renamed or
    # removed tile does no harm. Format and merge rule: ``tutti.overview_prefs``.
    overview_prefs: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    # Personal layout of the start page "Für mich" (#1365): ``{"order": [block key…],
    # "hidden": [block key…]}``, ``NULL`` for the default. Format: ``tutti.home_blocks.layout``.
    home_prefs: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))
    # Who keeps the membership (#713): the board by hand, or the card index of the club, which
    # adds and ends it with the area periods of the linked person (``membership_sync.py``)
    source: Mapped[MembershipSource] = mapped_column(
        string_enum(MembershipSource),
        default=MembershipSource.MANUAL,
        server_default="manual",
    )

    user: Mapped[User] = relationship()
    group: Mapped[Group] = relationship()
    instruments: Mapped[list["MemberInstrument"]] = relationship(
        back_populates="membership", cascade="all, delete-orphan"
    )
    roles: Mapped[list["GroupRole"]] = relationship(secondary="membership_roles")

    @property
    def role(self) -> Role:
        """Standard level of the member: editor when they hold the editor role, else member.

        Only a summary for the OIDC sync and the API; what a member may do comes from the
        permissions of all their roles.

        :return: ``Role.EDITOR`` or ``Role.MEMBER``.
        """
        if any(role.key == Role.EDITOR for role in self.roles):
            return Role.EDITOR
        return Role.MEMBER


class MemberInstrument(Base):
    """Instrument, tuning and part a member plays in a group.

    Without tuning the member gets the parts of every tuning of the instrument, without part every
    part (#282, ``is_own_file``).
    """

    __tablename__ = "member_instruments"
    __table_args__ = (
        UniqueConstraint(
            "membership_id",
            "instrument_id",
            "tuning",
            "part",
            postgresql_nulls_not_distinct=True,
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    membership_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("memberships.id", ondelete="CASCADE")
    )
    instrument_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("instruments.id"))
    # Tuning and part designation (tutti.parts), each empty for "all"
    tuning: Mapped[str | None] = mapped_column(String(20))
    part: Mapped[str | None] = mapped_column(String(20))

    membership: Mapped[Membership] = relationship(back_populates="instruments")
    instrument: Mapped[Instrument] = relationship()

    @property
    def label(self) -> str:
        """Names the entry for the profile and the member list.

        :return: Instrument with tuning and part, e.g. ``Klarinette in B 2``.
        """
        return describe(self.instrument.name, self.tuning, self.part)
