# SPDX-License-Identifier: AGPL-3.0-or-later
"""Member records of a club (module "Mitgliederverwaltung", #709): people, contacts and histories.

The card index belongs to the account (the club), not to a group: every group of the account
that has the module switched on sees the same people. A person (``register_people``) holds the
master data of the sheet; a login (``user_id``) is optional, so supporters, honorary members and
children have a record too. Contacts carry a kind, a scope and the level they may be passed on to.

Status, area and function are histories: a person may hold several at the same time, each with a
start day and an optional end day (open = still running). The names to choose from are a list per
account (``register_values``, kinds ``status``, ``area``, ``function``, ``qualification``,
``relation``); the order of the list decides which running status is the main status. An area may
point at a group, a function at a role of a group (the holder has the role while it runs). The
instruments of a person point at the shared instrument catalog and carry a rank (1 = main
instrument). A person can be given a personal access link (``register_access_links``, #713): a
single-use token, stored only as a hash, that lets the owner of the record sign in and link their
login to it. The dated consents of a person (``register_consents``, #715) and the notes for the
keeper about changes a member made to their own sheet (``register_change_notices``) hold only
what they need: no values of the changed data. Custom fields (``register_fields``, #716) are
definitions per club, their values (``register_field_values``) are text per person; the photo of a
person is a file in the store (``photo_key``, ``photo_size_bytes`` for the storage counter).

``change_seq`` numbers every change of a person for the offline sync of the app (#726); the counter
is ``accounts.register_change_seq``, the card index belongs to the account. Deleting the account
deletes the whole card index. Rows are written through ``modules/mitglieder/register.py`` and
later services only.
"""

import uuid
from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from tutti.models.base import Base, string_enum, utc_now
from tutti.models.fee_books import OfBooks, books_key


class ValueKind(StrEnum):
    """Which list of values a ``RegisterValue`` belongs to."""

    STATUS = "status"
    AREA = "area"
    FUNCTION = "function"
    QUALIFICATION = "qualification"
    RELATION = "relation"


class StatusMeaning(StrEnum):
    """What a status of the value list means, whatever the club calls it (#1066)."""

    ACTIVE = "active"
    SUPPORTING = "supporting"
    HONORARY = "honorary"
    EXTERNAL = "external"
    HELPER = "helper"
    GUEST = "guest"
    LEFT = "left"
    DECEASED = "deceased"


class ContactKind(StrEnum):
    """Kind of a contact entry."""

    PHONE = "phone"
    MOBILE = "mobile"
    FAX = "fax"
    EMAIL = "email"


class ContactScope(StrEnum):
    """Whether a contact is private or the person's business contact."""

    PRIVATE = "private"
    BUSINESS = "business"


class Sharing(StrEnum):
    """To whom a contact may be passed on: board only, the own club or the association."""

    INTERN = "intern"
    CLUB = "verein"
    ASSOCIATION = "verband"


class ConsentKind(StrEnum):
    """What a member consented to (#715); the dated consents of the own master sheet."""

    PHOTO_WEB = "photo_web"
    PHOTO_TUTTI = "photo_tutti"
    ASSOCIATION = "association"
    BIRTHDAY = "birthday"


class ChangeGroup(StrEnum):
    """Which part of the sheet a member changed themselves (#715); names only, never values."""

    ADDRESS = "address"
    CONTACT = "contact"
    SHARING = "sharing"
    CONSENT = "consent"
    PHOTO = "photo"


class ListColumnKind(StrEnum):
    """What a column of a list the club made itself shows (#1439)."""

    NUMBER = "number"
    NAME = "name"
    FIRST_NAME = "first_name"
    LAST_NAME = "last_name"
    STREET = "street"
    POSTAL_CODE = "postal_code"
    CITY = "city"
    BIRTHDAY = "birthday"
    AGE = "age"
    MOBILE = "mobile"
    PHONE = "phone"
    EMAIL = "email"
    STATUS = "status"
    AREAS = "areas"
    FUNCTIONS = "functions"
    INSTRUMENTS = "instruments"
    JOINED = "joined"
    MEMBER_YEARS = "member_years"
    # A custom field of the club, and an empty column to fill in by hand
    FIELD = "field"
    BLANK = "blank"


class ListGrouping(StrEnum):
    """By what the people of such a list are grouped (#1439)."""

    AREA = "area"
    STATUS = "status"
    FUNCTION = "function"
    INSTRUMENT = "instrument"
    CITY = "city"


class FieldKind(StrEnum):
    """Type of a custom field of the card index (#716); the value is stored as text and parsed."""

    TEXT = "text"
    NUMBER = "number"
    DATE = "date"
    BOOL = "bool"
    CHOICE = "choice"


class FieldVisibility(StrEnum):
    """Who sees the values of a custom field (#716): every reader or only who may edit."""

    READ = "lesen"
    EDIT = "bearbeiten"


class HonourIssuer(StrEnum):
    """Who awards an honour of the catalogue (#717): the association, the club or the district."""

    ASSOCIATION = "verband"
    CLUB = "verein"
    DISTRICT = "kreis"


class HonourBasis(StrEnum):
    """What the years of an honour count (#717); ``none`` is an honour without a rule.

    ``supporting_years`` and ``total_years`` are the series for people who support the club and no
    longer play (#1404). ``conditions`` has several rules of which one is enough
    (``RegisterHonourCondition``, #1441).
    """

    ACTIVE_YEARS = "active_years"
    MEMBER_YEARS = "member_years"
    FUNCTION_YEARS = "function_years"
    SUPPORTING_YEARS = "supporting_years"
    TOTAL_YEARS = "total_years"
    CONDITIONS = "conditions"
    NONE = "none"


class HonourState(StrEnum):
    """Whether an honour of a person is only planned for a year or already awarded (#717)."""

    PLANNED = "planned"
    AWARDED = "awarded"


def _created_at() -> Mapped[datetime]:
    """Builds the column of the creation time.

    :return: Mapped column.
    """
    return mapped_column(DateTime(timezone=True), default=utc_now)


def _updated_at() -> Mapped[datetime]:
    """Builds the column of the time of the last change.

    :return: Mapped column.
    """
    return mapped_column(DateTime(timezone=True), default=utc_now, onupdate=utc_now)


class RegisterValue(Base):
    """One entry of a value list of the account: a status, area, function and so on."""

    __tablename__ = "register_values"
    __table_args__ = (
        # Names are unique ignoring case, as ``values.py`` checks (#710)
        Index(
            "uq_register_values_account_kind_name",
            "account_id",
            "kind",
            func.lower(text("name")),
            unique=True,
        ),
        CheckConstraint("meaning IS NULL OR kind = 'status'", name="meaning_of_status"),
        CheckConstraint("NOT other_club OR kind = 'status'", name="other_club_of_status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    account_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("accounts.id", ondelete="CASCADE"))
    kind: Mapped[ValueKind] = mapped_column(string_enum(ValueKind))
    name: Mapped[str] = mapped_column(String(120))
    # Only for a status: what it means, ``None`` for a membership without a rule of its own. Every
    # rule goes by this, never by the name, which the club may change (#1066)
    meaning: Mapped[StatusMeaning | None] = mapped_column(string_enum(StatusMeaning))
    # Only for a status: the time was spent in another club of the association. It counts for the
    # honours like any other, except for one with ``RegisterHonour.own_club_only`` (#1440)
    other_club: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))
    # Order inside the list of the kind; the first running status is the main status
    position: Mapped[int] = mapped_column(Integer, default=0, server_default=text("0"))
    # Only for an area: the group whose members it stands for
    group_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("groups.id", ondelete="SET NULL"))
    # Only for a function: the role the holder has while the function runs
    role_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("roles.id", ondelete="SET NULL"))
    # Only for a function: what the association calls it ("offizielle Verbandsbezeichnung"), empty
    # when it is the name (#722)
    association_name: Mapped[str] = mapped_column(String(120), default="", server_default="")
    # An archived value stays on old records but is no longer offered
    archived: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))
    # Only for a relation (#716): what the other person is called seen from the second person,
    # empty when both sides carry the same name (spouse); ``name`` is what person A is to B
    reverse_name: Mapped[str] = mapped_column(String(120), default="", server_default="")
    # Only for a relation: person A may keep the data of the minor person B up to date ("Meine
    # Daten", ``access.maintainable_people``)
    guardian: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))


class RegisterPerson(Base):
    """A person of the card index with the master data of the sheet."""

    __tablename__ = "register_people"
    __table_args__ = (
        UniqueConstraint("account_id", "member_number", name="uq_register_people_account_number"),
        UniqueConstraint("account_id", "user_id", name="uq_register_people_account_user"),
        Index("ix_register_people_account_id_change_seq", "account_id", "change_seq"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    account_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("accounts.id", ondelete="CASCADE"), index=True
    )
    # Free to choose, by default the next free number (``register.next_member_number``)
    member_number: Mapped[str] = mapped_column(String(32))
    salutation: Mapped[str] = mapped_column(String(64), default="", server_default="")
    first_name: Mapped[str] = mapped_column(String(120), default="", server_default="")
    last_name: Mapped[str] = mapped_column(String(120), default="", server_default="")
    birth_name: Mapped[str] = mapped_column(String(120), default="", server_default="")
    birth_date: Mapped[date | None] = mapped_column(Date)
    birth_place: Mapped[str] = mapped_column(String(120), default="", server_default="")
    marital_status: Mapped[str] = mapped_column(String(64), default="", server_default="")
    wedding_date: Mapped[date | None] = mapped_column(Date)
    occupation: Mapped[str] = mapped_column(String(120), default="", server_default="")
    street: Mapped[str] = mapped_column(String(200), default="", server_default="")
    postal_code: Mapped[str] = mapped_column(String(32), default="", server_default="")
    city: Mapped[str] = mapped_column(String(120), default="", server_default="")
    district: Mapped[str] = mapped_column(String(120), default="", server_default="")
    country: Mapped[str] = mapped_column(String(120), default="", server_default="")
    # A short note shown in lists; the memo is the long text, only for people who may edit
    remark: Mapped[str] = mapped_column(String(255), default="", server_default="")
    memo: Mapped[str] = mapped_column(Text, default="", server_default="")
    # Exempt from the GEMA fee of the club
    gema_free: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))
    # Wants no further honours: never falls due again, what was awarded or planned stays (#1410)
    no_honours: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))
    # The login of the person, if there is one; the record stays when the user is deleted
    user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    # Key of the portrait in the file store
    photo_key: Mapped[str | None] = mapped_column(String(255))
    # Size of that file, counted in the storage of the account (#716)
    photo_size_bytes: Mapped[int] = mapped_column(BigInteger, default=0, server_default=text("0"))
    change_seq: Mapped[int] = mapped_column(BigInteger, default=0, server_default=text("0"))
    # The day the personal data were erased after the leaving and the retention period (#724);
    # name, number, honours and periods stay as the chronicle
    erased_on: Mapped[date | None] = mapped_column(Date)
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = _updated_at()


class RegisterSyncDeletion(Base):
    """A person deleted from the card index, kept for the offline sync of the app (#726).

    The record carries the change number of the deletion in ``accounts.register_change_seq`` and
    no personal data: only the id the app knows the person by. Records expire after 90 days and
    raise ``accounts.register_change_floor``; an older cursor then needs a full sync.
    """

    __tablename__ = "register_sync_deletions"
    __table_args__ = (
        Index("ix_register_sync_deletions_account_id_change_seq", "account_id", "change_seq"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    account_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("accounts.id", ondelete="CASCADE"))
    # No foreign key: the record outlives the deleted person to report it
    person_id: Mapped[uuid.UUID]
    change_seq: Mapped[int] = mapped_column(BigInteger)
    deleted_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, index=True
    )


class RegisterContact(Base):
    """A phone number or email address of a person."""

    __tablename__ = "register_contacts"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    person_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("register_people.id", ondelete="CASCADE"), index=True
    )
    kind: Mapped[ContactKind] = mapped_column(string_enum(ContactKind))
    scope: Mapped[ContactScope] = mapped_column(
        string_enum(ContactScope), default=ContactScope.PRIVATE, server_default="private"
    )
    value: Mapped[str] = mapped_column(String(255))
    remark: Mapped[str] = mapped_column(String(255), default="", server_default="")
    # Up to which level the value may be passed on, board only by default
    sharing: Mapped[Sharing] = mapped_column(
        string_enum(Sharing), default=Sharing.INTERN, server_default="intern"
    )
    position: Mapped[int] = mapped_column(Integer, default=0, server_default=text("0"))


class RegisterStatusPeriod(Base):
    """A status of a person from one day to another (open end = still running)."""

    __tablename__ = "register_status_periods"
    __table_args__ = (CheckConstraint("valid_to IS NULL OR valid_to >= valid_from", name="order"),)

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    person_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("register_people.id", ondelete="CASCADE"), index=True
    )
    value_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("register_values.id"), index=True)
    # Empty when nobody knows the day any more; the period then runs from the beginning (#722)
    valid_from: Mapped[date | None] = mapped_column(Date)
    valid_to: Mapped[date | None] = mapped_column(Date)
    remark: Mapped[str] = mapped_column(String(255), default="", server_default="")
    # Whether the time counts towards the years of membership of the honours
    counts_for_honours: Mapped[bool] = mapped_column(
        Boolean, default=True, server_default=text("true")
    )


class RegisterAreaPeriod(Base):
    """An area (instrument group, youth, supporters) a person belongs to for a time."""

    __tablename__ = "register_area_periods"
    __table_args__ = (CheckConstraint("valid_to IS NULL OR valid_to >= valid_from", name="order"),)

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    person_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("register_people.id", ondelete="CASCADE"), index=True
    )
    value_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("register_values.id"), index=True)
    # Empty when nobody knows the day any more; the period then runs from the beginning (#722)
    valid_from: Mapped[date | None] = mapped_column(Date)
    valid_to: Mapped[date | None] = mapped_column(Date)
    remark: Mapped[str] = mapped_column(String(255), default="", server_default="")


class RegisterFunctionPeriod(Base):
    """A function (chair, treasurer, conductor) a person holds for a time."""

    __tablename__ = "register_function_periods"
    __table_args__ = (CheckConstraint("valid_to IS NULL OR valid_to >= valid_from", name="order"),)

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    person_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("register_people.id", ondelete="CASCADE"), index=True
    )
    value_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("register_values.id"), index=True)
    # Empty when nobody knows the day any more; the period then runs from the beginning (#722)
    valid_from: Mapped[date | None] = mapped_column(Date)
    valid_to: Mapped[date | None] = mapped_column(Date)
    remark: Mapped[str] = mapped_column(String(255), default="", server_default="")


class RegisterInstrument(Base):
    """An instrument a person plays; rank 1 is the main instrument."""

    __tablename__ = "register_instruments"
    __table_args__ = (
        CheckConstraint(
            "valid_from IS NULL OR valid_to IS NULL OR valid_to >= valid_from",
            name="order",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    person_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("register_people.id", ondelete="CASCADE"), index=True
    )
    instrument_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("instruments.id"), index=True)
    rank: Mapped[int] = mapped_column(Integer, default=1, server_default=text("1"))
    valid_from: Mapped[date | None] = mapped_column(Date)
    valid_to: Mapped[date | None] = mapped_column(Date)
    remark: Mapped[str] = mapped_column(String(255), default="", server_default="")


class RegisterAccessLink(Base):
    """A personal access link of a person (#713): single use, limited in time, revocable.

    The link is ``/register/link/<token>``; only the SHA-256 hash of the token is stored, so a
    database dump does not hand out working links. A link is *open* while it is neither used,
    revoked nor expired. Creating a new link revokes the open ones of the person
    (``access_links.py``). Deleting the person deletes its links.
    """

    __tablename__ = "register_access_links"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    account_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("accounts.id", ondelete="CASCADE"), index=True
    )
    person_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("register_people.id", ondelete="CASCADE"), index=True
    )
    # Hex SHA-256 of the token; the token itself is shown once when the link is created
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    created_at: Mapped[datetime] = _created_at()
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    used_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class RegisterConsent(Base):
    """The state of one consent of a person, with when and by whom it was last changed (#715).

    A missing row means "not given". The row is kept when a consent is withdrawn, so the date of
    the withdrawal stays. The history of every change is in the events of the person
    (``modules/mitglieder/history.py``). Deleting the person deletes its consents.
    """

    __tablename__ = "register_consents"
    __table_args__ = (
        UniqueConstraint("person_id", "kind", name="uq_register_consents_person_kind"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    person_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("register_people.id", ondelete="CASCADE"), index=True
    )
    kind: Mapped[ConsentKind] = mapped_column(string_enum(ConsentKind))
    granted: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))
    # When the consent was given or withdrawn last
    changed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    # Who set it: the member themselves or the keeper on a paper consent; kept when the user goes
    changed_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )


class RegisterBankAccess(Base):
    """One look at or change of bank data, without the data themselves (#724).

    Written when somebody opens the bank data of a person, changes or deletes them, or takes them
    into an information file. It names the person by member number (the name may be erased
    later), the user by id and name, and what happened. Rows are kept when the person or the user
    goes; they never hold an IBAN or any other bank value.
    """

    __tablename__ = "register_bank_access"
    __table_args__ = (Index("ix_register_bank_access_account_id_at", "account_id", "at"),)

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    account_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("accounts.id", ondelete="CASCADE"))
    person_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("register_people.id", ondelete="SET NULL")
    )
    member_number: Mapped[str] = mapped_column(String(40), default="", server_default="")
    user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    user_name: Mapped[str] = mapped_column(String(200), default="", server_default="")
    # view, change, delete, information or collect (the file of a fee run)
    action: Mapped[str] = mapped_column(String(16))
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class RegisterChangeNotice(Base):
    """A note for the keeper that a member changed a part of their own sheet (#715).

    One open notice per person and part: a second change of the same part only moves
    ``changed_at`` and ``changed_by_id``. The notice holds no values of the data, only which part
    changed (privacy rule of the module); the keeper ticks it off with ``done_at``.
    """

    __tablename__ = "register_change_notices"
    __table_args__ = (
        # One open notice per person and part, also under concurrent changes
        Index(
            "uq_register_change_notices_open",
            "person_id",
            "part",
            unique=True,
            postgresql_where=text("done_at IS NULL"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    account_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("accounts.id", ondelete="CASCADE"), index=True
    )
    person_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("register_people.id", ondelete="CASCADE"), index=True
    )
    part: Mapped[ChangeGroup] = mapped_column(string_enum(ChangeGroup))
    changed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    changed_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    done_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    done_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )


class RegisterImportMatch(Base):
    """A choice of a member import, kept for the next one (#722).

    ``kind`` is ``column`` (``source`` a header, ``target`` its role), ``salutation``, ``person``
    (``source`` a digest of the row, so the table says nothing about anybody), or the list a name
    belongs to: ``status``, ``area``, ``function``, ``qualification``, ``instrument``. ``target``
    is ``skip`` for a name that is left out; otherwise one of the three references is set. The
    names of the kinds ``honour``, ``relation`` and ``fee`` (#1376) have no reference: ``target``
    holds the id, and one that is gone counts as no choice.
    """

    __tablename__ = "register_import_matches"
    __table_args__ = (
        UniqueConstraint("account_id", "kind", "source", name="uq_register_import_matches_source"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    account_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("accounts.id", ondelete="CASCADE"))
    kind: Mapped[str] = mapped_column(String(20))
    source: Mapped[str] = mapped_column(String(300))
    target: Mapped[str] = mapped_column(String(64), default="", server_default="")
    person_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("register_people.id", ondelete="CASCADE"), index=True
    )
    value_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("register_values.id", ondelete="CASCADE"), index=True
    )
    instrument_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("instruments.id", ondelete="CASCADE"), index=True
    )


class RegisterField(Base):
    """A custom field of the card index (#716): a name, a type and who may see its values.

    Fields belong to the club (account), like the value lists. ``choices`` holds the options of a
    ``choice`` field and is empty for every other kind. A field with the visibility ``bearbeiten``
    is invisible to readers who only hold ``mitglieder.lesen``: in the list, on the sheet, in the
    API and in the export (``modules/mitglieder/fields.py`` decides, nothing else asks the table).
    Deleting a field deletes its values.
    """

    __tablename__ = "register_fields"
    __table_args__ = (
        # Names are unique ignoring case, as ``fields.py`` checks
        Index(
            "uq_register_fields_account_name",
            "account_id",
            func.lower(text("name")),
            unique=True,
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    account_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("accounts.id", ondelete="CASCADE"))
    name: Mapped[str] = mapped_column(String(120))
    kind: Mapped[FieldKind] = mapped_column(string_enum(FieldKind))
    choices: Mapped[list[str]] = mapped_column(
        ARRAY(String(120)), default=list, server_default=text("'{}'")
    )
    visibility: Mapped[FieldVisibility] = mapped_column(
        string_enum(FieldVisibility), default=FieldVisibility.READ, server_default="lesen"
    )
    position: Mapped[int] = mapped_column(Integer, default=0, server_default=text("0"))
    created_at: Mapped[datetime] = _created_at()


class RegisterFieldValue(Base):
    """The value of one custom field for one person (#716), kept as text in a fixed notation.

    Numbers are written with a dot, dates as ISO dates, yes/no as ``1`` or ``0``; ``fields.py``
    parses and formats them. A person without a row has no value. Deleting the person or the field
    deletes the row.
    """

    __tablename__ = "register_field_values"
    __table_args__ = (
        UniqueConstraint("person_id", "field_id", name="uq_register_field_values_person_field"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    person_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("register_people.id", ondelete="CASCADE"), index=True
    )
    field_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("register_fields.id", ondelete="CASCADE"), index=True
    )
    value: Mapped[str] = mapped_column(String(500))


class RegisterRelation(Base):
    """A relation between two people of the card index, stored once (#716).

    Read "A is <name of the kind> of B": with the kind "Elternteil" (reverse "Kind") person A is
    the parent of person B. The sheet of B shows "Elternteil: A", the sheet of A shows "Kind: B"
    (``modules/mitglieder/relations.py``). A kind flagged ``guardian`` lets A keep the data of B up
    to date while B is a minor without a login of their own. Deleting a person deletes their
    relations; a kind in use cannot be deleted (``values.delete_value``).
    """

    __tablename__ = "register_relations"
    __table_args__ = (
        UniqueConstraint(
            "person_a_id", "kind_value_id", "person_b_id", name="uq_register_relations_triple"
        ),
        CheckConstraint("person_a_id <> person_b_id", name="distinct_people"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    account_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("accounts.id", ondelete="CASCADE"), index=True
    )
    person_a_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("register_people.id", ondelete="CASCADE"), index=True
    )
    kind_value_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("register_values.id"), index=True)
    person_b_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("register_people.id", ondelete="CASCADE"), index=True
    )
    created_at: Mapped[datetime] = _created_at()
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )


class RegisterHonour(Base):
    """An honour of the catalogue of a club (#717): a name, who awards it and when it falls due.

    The catalogue belongs to the club (account), like the value lists. ``basis`` says what the
    ``years`` count: the active years (status periods that count for the honours), the years of
    membership (all status periods of a member), the years in one function
    (``function_value_id``), in several ones together (``offices``, #1454) or in any (both empty),
    the years as a supporting member or active and supporting years together (from
    ``min_active_years`` active ones on, #1404); ``none`` is an honour without a rule that is only
    entered by hand and never falls due. With ``max_years_after_end`` it only
    falls due so many years after the counted time ended, and with ``own_club_only`` the time in
    another club does not count (#1440). With the basis ``conditions`` the honour has no ``years``
    of its own but ``conditions``, of which one is enough, and the functions whose years they count
    (``offices``, #1441). ``grants_honorary`` marks the honorary membership: honorary members are
    not suggested for it. An archived honour stays on the people
    who hold it but is no longer offered or computed. Rows are written through
    ``modules/mitglieder/honours.py``.
    """

    __tablename__ = "register_honours"
    __table_args__ = (
        # Names are unique ignoring case, as ``honours.py`` checks
        Index(
            "uq_register_honours_account_name",
            "account_id",
            func.lower(text("name")),
            unique=True,
        ),
        CheckConstraint(
            "(basis IN ('none', 'conditions') AND years IS NULL) OR "
            "(basis NOT IN ('none', 'conditions') AND years > 0)",
            name="rule",
        ),
        CheckConstraint(
            "min_active_years = 0 OR (min_active_years > 0 AND basis = 'total_years')",
            name="min_active_years",
        ),
        CheckConstraint(
            "max_years_after_end IS NULL OR "
            "(max_years_after_end > 0 AND basis NOT IN ('none', 'conditions'))",
            name="max_years_after_end",
        ),
        CheckConstraint(
            "NOT own_club_only OR basis NOT IN ('none', 'function_years')", name="own_club_only"
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    account_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("accounts.id", ondelete="CASCADE"))
    name: Mapped[str] = mapped_column(String(120))
    issuer: Mapped[HonourIssuer] = mapped_column(
        string_enum(HonourIssuer), default=HonourIssuer.CLUB, server_default="verein"
    )
    basis: Mapped[HonourBasis] = mapped_column(
        string_enum(HonourBasis), default=HonourBasis.NONE, server_default="none"
    )
    # Years that must be reached; only with a rule that has one number of years (``basis`` neither
    # ``none`` nor ``conditions``)
    years: Mapped[int | None] = mapped_column(Integer)
    # Only for ``function_years``: the function whose years count when it is exactly one; several
    # ones are in ``offices``. ``honours.chosen_functions`` reads both
    function_value_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("register_values.id", ondelete="SET NULL")
    )
    # Only for ``total_years``: active years somebody needs before both count together, 0 for none
    min_active_years: Mapped[int] = mapped_column(Integer, default=0, server_default=text("0"))
    # How many years the end of the counted time may lie back, no limit when empty
    max_years_after_end: Mapped[int | None] = mapped_column(Integer)
    # Leaves out the statuses with ``RegisterValue.other_club``; not for functions, nobody can tell
    # which club they belong to
    own_club_only: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=text("false")
    )
    # The honour is the honorary membership (#1441)
    grants_honorary: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=text("false")
    )
    position: Mapped[int] = mapped_column(Integer, default=0, server_default=text("0"))
    archived: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))
    created_at: Mapped[datetime] = _created_at()

    # Every list of the catalogue shows both, so they are loaded with it
    conditions: Mapped[list["RegisterHonourCondition"]] = relationship(
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="RegisterHonourCondition.position",
        lazy="selectin",
    )
    offices: Mapped[list["RegisterHonourOffice"]] = relationship(
        cascade="all, delete-orphan", passive_deletes=True, lazy="selectin"
    )


class RegisterHonourCondition(Base):
    """One of the conditions of an honour with the basis ``conditions`` (#1441).

    Asks for ``member_years`` of membership and for ``office_years`` in the functions of the honour
    (``RegisterHonourOffice``), 0 for none. Somebody who meets one condition reaches the honour.
    """

    __tablename__ = "register_honour_conditions"
    __table_args__ = (CheckConstraint("member_years > 0 AND office_years >= 0", name="years"),)

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    account_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("accounts.id", ondelete="CASCADE"), index=True
    )
    honour_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("register_honours.id", ondelete="CASCADE"), index=True
    )
    position: Mapped[int] = mapped_column(Integer, default=0, server_default=text("0"))
    member_years: Mapped[int] = mapped_column(Integer)
    office_years: Mapped[int] = mapped_column(Integer, default=0, server_default=text("0"))


class RegisterHonourOffice(Base):
    """A function whose years count for an honour.

    As years in office for its conditions (#1441) or, when a ``function_years`` rule counts several
    functions, together with the others (#1454). A single function of such a rule stays in
    ``RegisterHonour.function_value_id``.
    """

    __tablename__ = "register_honour_offices"

    honour_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("register_honours.id", ondelete="CASCADE"), primary_key=True
    )
    value_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("register_values.id", ondelete="CASCADE"), primary_key=True, index=True
    )
    account_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("accounts.id", ondelete="CASCADE"), index=True
    )


class RegisterPersonHonour(Base):
    """An honour of a person (#717): planned for a year or awarded on a day.

    A person holds an honour of the catalogue once. ``planned`` entries carry the ``year`` of the
    ceremony, ``awarded`` ones the day (``awarded_on``) and the occasion (a concert, the general
    assembly, free text). The certificate is a file in the store below the folder of the person
    (``accounts/<account>/register/<person>/honours/``); its size counts in the storage of the
    account. Deleting the person deletes its entries (``honours.drop_person_files`` removes the
    files first), a catalogue entry in use cannot be deleted, only archived.
    """

    __tablename__ = "register_person_honours"
    __table_args__ = (
        UniqueConstraint("person_id", "honour_id", name="uq_register_person_honours_person_honour"),
        CheckConstraint(
            "(state = 'planned' AND year IS NOT NULL) OR "
            "(state = 'awarded' AND awarded_on IS NOT NULL)",
            name="dated",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    account_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("accounts.id", ondelete="CASCADE"), index=True
    )
    person_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("register_people.id", ondelete="CASCADE"), index=True
    )
    honour_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("register_honours.id"), index=True)
    state: Mapped[HonourState] = mapped_column(string_enum(HonourState))
    # Year of the ceremony of a planned honour; kept when it is awarded
    year: Mapped[int | None] = mapped_column(Integer)
    awarded_on: Mapped[date | None] = mapped_column(Date)
    occasion: Mapped[str] = mapped_column(String(200), default="", server_default="")
    remark: Mapped[str] = mapped_column(String(255), default="", server_default="")
    # The certificate in the file store: key, name of the upload, media type and size
    certificate_key: Mapped[str | None] = mapped_column(String(255))
    certificate_name: Mapped[str] = mapped_column(String(255), default="", server_default="")
    certificate_type: Mapped[str] = mapped_column(String(64), default="", server_default="")
    certificate_size_bytes: Mapped[int] = mapped_column(
        BigInteger, default=0, server_default=text("0")
    )
    created_at: Mapped[datetime] = _created_at()
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    updated_at: Mapped[datetime] = _updated_at()


class RegisterPersonQualification(Base):
    """A qualification of a person (#718): a badge, a course or a card with its day and expiry.

    The name comes from the value list ``qualification`` of the club (Leistungsabzeichen D1 to D3,
    conductor course, youth leader card, first aid, the day the extended certificate of good
    conduct was inspected ...). ``obtained_on`` is the day it was earned or checked, empty when
    unknown, ``valid_to`` the last day it counts, empty for one that never expires. A person may
    hold the same qualification several times (a first-aid course is renewed). The proof is a file
    in the store below the folder of the person
    (``accounts/<account>/register/<person>/qualifications/``); its size counts in the storage of
    the account. A certificate of good conduct is entered with the day of inspection and no file:
    its content is never kept. Deleting the person deletes the entries
    (``qualifications.drop_person_files`` removes the files first), a value in use cannot be
    deleted, only archived.
    """

    __tablename__ = "register_qualifications"
    __table_args__ = (CheckConstraint("valid_to IS NULL OR valid_to >= obtained_on", name="order"),)

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    account_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("accounts.id", ondelete="CASCADE"), index=True
    )
    person_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("register_people.id", ondelete="CASCADE"), index=True
    )
    kind_value_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("register_values.id"), index=True)
    # Empty when nobody knows the day any more (#722)
    obtained_on: Mapped[date | None] = mapped_column(Date)
    valid_to: Mapped[date | None] = mapped_column(Date)
    remark: Mapped[str] = mapped_column(String(255), default="", server_default="")
    # The proof in the file store: key, name of the upload, media type and size
    proof_key: Mapped[str | None] = mapped_column(String(255))
    proof_name: Mapped[str] = mapped_column(String(255), default="", server_default="")
    proof_type: Mapped[str] = mapped_column(String(64), default="", server_default="")
    proof_size_bytes: Mapped[int] = mapped_column(BigInteger, default=0, server_default=text("0"))
    created_at: Mapped[datetime] = _created_at()
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL")
    )
    updated_at: Mapped[datetime] = _updated_at()


class RegisterTeacher(Base):
    """What the club keeps about a person as a teacher (#718), at most one row per person.

    The instruments are free text (a teacher may give lessons on instruments they do not play in
    the band), ``students`` and ``weekly_hours`` say how much they teach, ``hourly_rate`` is the
    pay per hour and only for people who may see the fees (``mitglieder.beitraege``). Empty
    numbers mean "not stated". Deleting the person deletes the row.
    """

    __tablename__ = "register_teachers"
    __table_args__ = (
        CheckConstraint("students IS NULL OR students >= 0", name="students"),
        CheckConstraint("weekly_hours IS NULL OR weekly_hours >= 0", name="weekly_hours"),
        CheckConstraint("hourly_rate IS NULL OR hourly_rate >= 0", name="hourly_rate"),
    )

    person_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("register_people.id", ondelete="CASCADE"), primary_key=True
    )
    account_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("accounts.id", ondelete="CASCADE"), index=True
    )
    instruments: Mapped[str] = mapped_column(String(255), default="", server_default="")
    students: Mapped[int | None] = mapped_column(Integer)
    weekly_hours: Mapped[Decimal | None] = mapped_column(Numeric(5, 2))
    hourly_rate: Mapped[Decimal | None] = mapped_column(Numeric(8, 2))
    remark: Mapped[str] = mapped_column(String(255), default="", server_default="")
    updated_at: Mapped[datetime] = _updated_at()


class FeeRhythm(StrEnum):
    """How often a fee is due (#719)."""

    YEARLY = "yearly"
    HALF_YEARLY = "half_yearly"
    QUARTERLY = "quarterly"
    MONTHLY = "monthly"


class PaymentMethod(StrEnum):
    """How a person pays the fees (#719)."""

    DIRECT_DEBIT = "direct_debit"
    TRANSFER = "transfer"
    CASH = "cash"


class RegisterFeeKind(OfBooks, Base):
    """A kind of fee the club charges, e.g. "Förderndes Mitglied" with its amount (#719).

    The amount is per payment, the rhythm says how often it is due and ``due_month`` and
    ``due_day`` when (for a rhythm shorter than a year ``due_month`` is the first month of the
    cycle). ``suggest_max_age`` and ``suggest_status_id`` mark who the kind is suggested for
    (a reduced fee for the young or for a status); they only suggest, nothing assigns a kind
    by itself. A family fee (``family``) is paid by one person for several. A kind in use cannot
    be deleted, only archived. It belongs to one legal entity (``books_id``, #1391).
    """

    __tablename__ = "register_fee_kinds"
    __table_args__ = (
        UniqueConstraint("account_id", "name", name="uq_register_fee_kinds_name"),
        CheckConstraint("amount >= 0", name="amount"),
        CheckConstraint("due_month BETWEEN 1 AND 12", name="due_month"),
        CheckConstraint("due_day BETWEEN 1 AND 28", name="due_day"),
        books_key(),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    account_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("accounts.id", ondelete="CASCADE"), index=True
    )
    name: Mapped[str] = mapped_column(String(100))
    amount: Mapped[Decimal] = mapped_column(Numeric(8, 2))
    rhythm: Mapped[FeeRhythm] = mapped_column(string_enum(FeeRhythm), default=FeeRhythm.YEARLY)
    due_month: Mapped[int] = mapped_column(Integer, default=1, server_default=text("1"))
    due_day: Mapped[int] = mapped_column(Integer, default=1, server_default=text("1"))
    suggest_max_age: Mapped[int | None] = mapped_column(Integer)
    suggest_status_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("register_values.id", ondelete="SET NULL")
    )
    family: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))
    archived: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))
    position: Mapped[int] = mapped_column(Integer, default=0, server_default=text("0"))
    created_at: Mapped[datetime] = _created_at()


class RegisterPersonFee(Base):
    """A fee kind assigned to a person for a time (#719).

    ``amount`` replaces the amount of the kind when set, ``exempt`` makes the person free of the
    fee (honorary member). For a family fee ``payer_person_id`` is the person who pays; the
    others of the family are assigned the kind with that payer. Deleting the person deletes
    the rows; the payer is only forgotten.
    """

    __tablename__ = "register_person_fees"
    __table_args__ = (
        CheckConstraint("valid_to IS NULL OR valid_to >= valid_from", name="order"),
        CheckConstraint("amount IS NULL OR amount >= 0", name="amount"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    account_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("accounts.id", ondelete="CASCADE"), index=True
    )
    person_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("register_people.id", ondelete="CASCADE"), index=True
    )
    fee_kind_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("register_fee_kinds.id"), index=True)
    valid_from: Mapped[date] = mapped_column(Date)
    valid_to: Mapped[date | None] = mapped_column(Date)
    amount: Mapped[Decimal | None] = mapped_column(Numeric(8, 2))
    exempt: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))
    payer_person_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("register_people.id", ondelete="SET NULL")
    )
    remark: Mapped[str] = mapped_column(String(255), default="", server_default="")


class MandateFields:
    """Mixin with a SEPA mandate a person gave to a legal entity (#719, #1391).

    ``mandate_first_used`` and ``mandate_last_used`` decide between first and recurring direct
    debit and the expiry after 36 months without use (#720). ``mandate_outdated`` says that the
    account changed since the mandate was signed: nothing is collected until its reference or its
    day is renewed. ``last_mandate_reference`` and ``last_mandate_date`` keep the mandate when its
    day is emptied, so the same one entered again is no new one.
    """

    mandate_reference: Mapped[str | None] = mapped_column(String(35))
    mandate_date: Mapped[date | None] = mapped_column(Date)
    mandate_first_used: Mapped[date | None] = mapped_column(Date)
    mandate_last_used: Mapped[date | None] = mapped_column(Date)
    mandate_outdated: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=text("false")
    )
    last_mandate_reference: Mapped[str | None] = mapped_column(String(35))
    last_mandate_date: Mapped[date | None] = mapped_column(Date)


class CreditorFields:
    """Mixin with how a legal entity charges its fees and collects them (#720, #1391).

    ``creditor_id`` is its Gläubiger-Identifikationsnummer, ``iban_token`` the account the debits
    are credited to (encrypted, see ``data_crypto``) and ``account_holder`` its holder when that is
    not the name of the legal entity. ``honorary_exempt`` says that honorary members pay it no fee
    (#1409). ``joining_form`` holds what its declaration of joining on paper says differently from
    the built-in texts (#1429, ``modules/mitglieder/joining_form.py``).
    """

    creditor_id: Mapped[str] = mapped_column(String(35), default="", server_default="")
    iban_token: Mapped[str] = mapped_column(Text, default="", server_default="")
    iban_hint: Mapped[str] = mapped_column(String(40), default="", server_default="")
    account_holder: Mapped[str] = mapped_column(String(100), default="", server_default="")
    honorary_exempt: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=text("false")
    )
    joining_form: Mapped[dict[str, Any]] = mapped_column(
        JSONB, default=dict, server_default=text("'{}'::jsonb")
    )


class RegisterBankAccount(MandateFields, Base):
    """Payment method, bank account and SEPA mandate of a person, one row per person (#719).

    The IBAN is only stored encrypted (``iban_token``, see ``data_crypto``); ``iban_hint`` keeps
    the country and the last four digits for the masked display. The mandate is the one for the
    club itself, its reference is unique there; one for a further legal entity is a row of
    ``RegisterMandate`` (#1391). Only people with ``mitglieder.beitraege`` see or change the row;
    a member sees a masked part of their own (``own.own_bank``).
    """

    __tablename__ = "register_bank_accounts"
    __table_args__ = (
        UniqueConstraint(
            "account_id", "mandate_reference", name="uq_register_bank_accounts_mandate_reference"
        ),
    )

    person_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("register_people.id", ondelete="CASCADE"), primary_key=True
    )
    account_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("accounts.id", ondelete="CASCADE"), index=True
    )
    payment_method: Mapped[PaymentMethod] = mapped_column(
        string_enum(PaymentMethod), default=PaymentMethod.TRANSFER, server_default="transfer"
    )
    iban_token: Mapped[str] = mapped_column(Text, default="", server_default="")
    iban_hint: Mapped[str] = mapped_column(String(40), default="", server_default="")
    bic: Mapped[str] = mapped_column(String(11), default="", server_default="")
    holder_name: Mapped[str] = mapped_column(String(100), default="", server_default="")
    holder_person_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("register_people.id", ondelete="SET NULL")
    )
    updated_at: Mapped[datetime] = _updated_at()


def _further_books_id() -> Mapped[uuid.UUID]:
    """Builds the column of the further books a row is about.

    :return: Part of the primary key.
    """
    return mapped_column(primary_key=True)


def _further_books_key() -> ForeignKeyConstraint:
    """Builds the reference to further books, which never are those of another account.

    :return: Constraint over both columns; the row goes with the books.
    """
    return ForeignKeyConstraint(
        ["books_id", "account_id"],
        ["accounting_books.id", "accounting_books.account_id"],
        ondelete="CASCADE",
    )


class RegisterMandate(MandateFields, Base):
    """SEPA mandate a person gave to a further legal entity of the account (#1391).

    A mandate for the club does not cover its friends' association. The bank account it was signed
    for and the payment method stay those of the person (``RegisterBankAccount``).
    """

    __tablename__ = "register_mandates"
    __table_args__ = (
        UniqueConstraint("books_id", "mandate_reference", name="uq_register_mandates_reference"),
        _further_books_key(),
    )

    person_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("register_people.id", ondelete="CASCADE"), primary_key=True
    )
    books_id: Mapped[uuid.UUID] = _further_books_id()
    account_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("accounts.id", ondelete="CASCADE"), index=True
    )
    updated_at: Mapped[datetime] = _updated_at()


class RegisterCreditor(CreditorFields, Base):
    """How a further legal entity of the account charges and collects its fees (#1391).

    Those of the club itself stand in ``RegisterSettings``.
    """

    __tablename__ = "register_creditors"
    __table_args__ = (_further_books_key(),)

    books_id: Mapped[uuid.UUID] = _further_books_id()
    account_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("accounts.id", ondelete="CASCADE"), index=True
    )


class RegisterSettings(CreditorFields, Base):
    """Settings of the member records of a club (#719), one row per account.

    The fields of ``CreditorFields`` are those of the club itself, a further legal entity has a
    row of ``RegisterCreditor`` (#1391).
    """

    __tablename__ = "register_settings"

    account_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("accounts.id", ondelete="CASCADE"), primary_key=True
    )
    # Months after leaving until the personal data may be erased (#724); the members who died:
    # ``None`` keeps them for the club chronicle, no reminder
    retention_left_months: Mapped[int] = mapped_column(Integer, default=24, server_default="24")
    retention_deceased_months: Mapped[int | None] = mapped_column(Integer)
    # Keep name, number, honours and periods after the erasure; off deletes the whole record
    keep_chronicle: Mapped[bool] = mapped_column(Boolean, default=True, server_default=text("true"))
    # An awarded honour for active years stands for the steps of supporting members of the same
    # issuer up to the same number of years (#1440)
    active_covers_supporting: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=text("false")
    )
    # Honorary members get no further honours of the club, those of others still fall due (#1442)
    honorary_ends_club_honours: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=text("false")
    )


class RegisterOwnList(Base):
    """A list a club made for itself (#1439): which people, in which order, with which columns.

    Only the choice is stored, never the people, so the list is up to date whenever it is opened
    (``modules/mitglieder/own_lists.py`` keeps it, ``own_list_table.py`` fills it). The filters are
    those of the member list with the age and the month of birth on top. A filter refers to its
    value, and ``<filter>_name`` notes what it was called: a name without an id is a filter whose
    value was deleted since, and the list says so instead of showing everybody.
    """

    __tablename__ = "register_own_lists"
    __table_args__ = (
        # Names are unique ignoring case, as ``own_lists.py`` checks
        Index(
            "uq_register_own_lists_account_name",
            "account_id",
            func.lower(text("name")),
            unique=True,
        ),
        CheckConstraint("birth_month IS NULL OR birth_month BETWEEN 1 AND 12", name="birth_month"),
        CheckConstraint("incomplete IN ('', 'any', 'contacts', 'mandate')", name="incomplete"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    account_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("accounts.id", ondelete="CASCADE"))
    name: Mapped[str] = mapped_column(String(120))
    description: Mapped[str] = mapped_column(String(500), default="", server_default="")
    query: Mapped[str] = mapped_column(String(200), default="", server_default="")
    status_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("register_values.id", ondelete="SET NULL")
    )
    status_name: Mapped[str] = mapped_column(String(120), default="", server_default="")
    area_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("register_values.id", ondelete="SET NULL")
    )
    area_name: Mapped[str] = mapped_column(String(120), default="", server_default="")
    function_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("register_values.id", ondelete="SET NULL")
    )
    function_name: Mapped[str] = mapped_column(String(120), default="", server_default="")
    instrument_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("instruments.id", ondelete="SET NULL")
    )
    instrument_name: Mapped[str] = mapped_column(String(120), default="", server_default="")
    field_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("register_fields.id", ondelete="SET NULL")
    )
    field_name: Mapped[str] = mapped_column(String(120), default="", server_default="")
    field_value: Mapped[str] = mapped_column(String(500), default="", server_default="")
    unguarded: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))
    # One of ``people.Incomplete``, empty for none
    incomplete: Mapped[str] = mapped_column(String(16), default="", server_default="")
    former: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))
    age_from: Mapped[int | None] = mapped_column(Integer)
    age_to: Mapped[int | None] = mapped_column(Integer)
    birth_month: Mapped[int | None] = mapped_column(Integer)
    # One of ``own_lists.SORTS``, a leading ``-`` reverses
    sort: Mapped[str] = mapped_column(String(16), default="name", server_default="name")
    group_by: Mapped[ListGrouping | None] = mapped_column(string_enum(ListGrouping))
    # The PDF across instead of upright
    landscape: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))
    created_at: Mapped[datetime] = _created_at()

    columns: Mapped[list["RegisterOwnListColumn"]] = relationship(
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="RegisterOwnListColumn.position",
        lazy="selectin",
    )


class RegisterOwnListColumn(Base):
    """A column of a list the club made itself (#1439).

    ``label`` is the heading of an empty column. For a custom field it notes the name of the field,
    so a column whose field was deleted (``field_id`` empty) can still be named.
    """

    __tablename__ = "register_own_list_columns"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    account_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("accounts.id", ondelete="CASCADE"), index=True
    )
    list_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("register_own_lists.id", ondelete="CASCADE"), index=True
    )
    position: Mapped[int] = mapped_column(Integer, default=0, server_default=text("0"))
    kind: Mapped[ListColumnKind] = mapped_column(string_enum(ListColumnKind))
    field_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("register_fields.id", ondelete="SET NULL")
    )
    label: Mapped[str] = mapped_column(String(120), default="", server_default="")
