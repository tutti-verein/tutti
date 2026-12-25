# SPDX-License-Identifier: AGPL-3.0-or-later
"""Model of a user known from the identity provider."""

import uuid
from datetime import datetime
from enum import StrEnum

from sqlalchemy import Boolean, ColumnElement, DateTime, ForeignKey, String, text
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.ext.hybrid import hybrid_property
from sqlalchemy.orm import Mapped, mapped_column

from tutti.models.base import Base, string_enum, utc_now

# Subject of the former service users of the MCP server (#378): ``mcp:<client>``. Since #457 the
# MCP server acts as the signed-in member and creates none; existing ones stay as actors of older
# history entries, never log in and are never offered as members
SERVICE_SUBJECT_PREFIX = "mcp:"


class OnboardingState(StrEnum):
    """Where a user stands with setting up their profile after the first login (#534).

    ``welcome`` shows the welcome note with "Profil einrichten", ``open`` only a quiet hint after
    "Später"; ``done`` and ``skipped`` show nothing. Only users created by a login start with
    ``welcome``; users from before #534 and those of the seeds count as ``done``.
    """

    WELCOME = "welcome"
    OPEN = "open"
    DONE = "done"
    SKIPPED = "skipped"


class User(Base):
    """User created on the first login.

    ``is_admin`` comes from the OIDC admin groups and is never stored per group. The web login
    stores it (``stored_admin``); a request with a token decides it for itself with
    ``decide_admin``, because a token may lack the groups the login got. A token that names the
    groups without an admin group takes the stored right away, none ever stores it (#1081).
    The ``picture_*`` columns describe the stored profile picture, see ``tutti.avatars``.
    """

    __tablename__ = "users"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    oidc_subject: Mapped[str] = mapped_column(unique=True)
    email: Mapped[str | None]
    # Claim the address came from at the last login: "email", or with OIDC_EMAIL_FROM_USERNAME
    # "preferred_username" or "upn" (#612); empty without address and for users not logged in since
    email_claim: Mapped[str | None] = mapped_column(String(32))
    display_name: Mapped[str]
    # What the last web login said, or no longer since a token named other groups; everything but
    # ``apply_claims`` reads ``is_admin``
    stored_admin: Mapped[bool] = mapped_column("is_admin", default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    last_login_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    # Sessions whose login is older count as logged out (factory reset, #531); empty for none
    sessions_valid_from: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Profile picture from the IdP: checksum, file type and time of the last fetch, all empty
    # without a picture. The file lies in DATA_DIR/users/<id>/.
    picture_sha256: Mapped[str | None]
    picture_type: Mapped[str | None]
    picture_fetched_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Where the picture comes from (#611): "manual" (uploaded by the member, never touched by a
    # login), "idp" or "gravatar"; empty without a picture, and for pictures from before the
    # column existed until the next login.
    picture_source: Mapped[str | None] = mapped_column(String(16))
    # Accent of the interface from the fixed palette (key), empty for the installation default
    accent: Mapped[str | None]
    # Color mode of the interface (#922): "light", "dark" or "system"; empty means no choice yet,
    # so the cookie of the device decides. Stored here so the choice holds on every device.
    color_mode: Mapped[str | None] = mapped_column(String(8))
    # Language of the web pages (#922): "de" or "en"; empty means "follow the browser". The API
    # never reads it, API clients name their language in Accept-Language.
    language: Mapped[str | None] = mapped_column(String(8))
    # Fields the score list shows next to the title (keys, see the module "noten"), empty for the
    # default; an empty list is a deliberate choice of the title only
    score_columns: Mapped[list[str] | None] = mapped_column(ARRAY(String))
    # Whether "Meine Mappe" shows the recording link of each piece (#530); stored here so the
    # choice holds on every device
    show_recordings: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=text("false")
    )
    # Group the start page opens right away (#255), chosen in the profile; it only counts while
    # the user may see the group, and goes when the group is deleted
    default_group_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("groups.id", ondelete="SET NULL")
    )
    # Setting up the profile after the first login (#534); the login sets ``welcome`` on new
    # users, everyone else starts as ``done``
    onboarding: Mapped[OnboardingState] = mapped_column(
        string_enum(OnboardingState),
        default=OnboardingState.DONE,
        server_default=OnboardingState.DONE.value,
    )

    # Answer of the token of this request, ``None`` without one; belongs to the object in memory,
    # so neither a commit stores it nor a rollback brings the stored value back
    _token_admin = None

    @hybrid_property
    def is_admin(self) -> bool:
        """Tells whether the user is app admin, in a query as of the last web login.

        :return: What the token of the request said, without one what the last web login stored.
        """
        return self.stored_admin if self._token_admin is None else self._token_admin

    @is_admin.inplace.setter
    def _is_admin_setter(self, value: bool) -> None:
        """Stores the flag, as the web login does.

        :param value: Whether the user is app admin.
        """
        self.stored_admin = value
        self._token_admin = None

    @is_admin.inplace.expression
    @classmethod
    def _is_admin_expression(cls) -> ColumnElement[bool]:
        """Names the stored column in a query.

        :return: The column.
        """
        return cls.stored_admin

    def decide_admin(self, value: bool) -> None:
        """Sets the flag for this request only, without storing it (#1081).

        :param value: Whether the token names an admin group.
        """
        self._token_admin = value
