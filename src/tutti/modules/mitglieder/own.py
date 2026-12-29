# SPDX-License-Identifier: AGPL-3.0-or-later
"""The own master sheet "Meine Daten" (#715): what a member sees and keeps up to date themselves.

A member whose login is linked to a record (``RegisterPerson.user_id``, #713) sees the whole entry
except the memo, and maintains three things: contacts (add, change, delete), the address and the
sharing level of each contact, plus their consents (``consents.py``). Name, birth data, periods,
status, functions, the memo and bank data stay with the keeper, the services here do not take them.
The member also keeps their photo (#716, ``photos.py``, a change leaves the notice "Foto") and sees
the custom fields with the visibility ``lesen`` (read only; ``bearbeiten`` fields stay hidden).
Whose records a user may maintain is decided in one place, ``access.maintainable_people``: the own
record and, since #716, the records of minor children without a login whose guardian the member is.
Everything refers to the record handed in, so the same services keep a child's sheet up to date;
``maintained_person`` finds the one a path names and answers 404 for anybody else.

Every change goes through at once. It writes an event to the history of the person that names the
changed field and never holds values (``history.py``), and it leaves a notice for the keeper
(``changes.py``, "Geänderte Daten"). Nothing here commits; the caller owns the transaction.

The bank data (#719) are read only and masked (``own_bank``, #1240), and only on the sheet of the
member themselves. The sheet of a minor says nothing about them, whoever opens it
(``bank_shown``): the fees of a child are usually paid from the account of a parent, which is
neither the child's business nor that of the other guardian. A look at the own data is no entry of
the access log (``bank_log.py``), which names who looked at those of
others.
"""

import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from tutti.access import GroupContext
from tutti.config import Settings
from tutti.error_codes import coded
from tutti.history.service import record_event
from tutti.i18n import _
from tutti.models import (
    ChangeGroup,
    ConsentKind,
    PaymentMethod,
    RegisterContact,
    RegisterPerson,
    User,
)
from tutti.modules.mitglieder import fee_entities, fees, photos
from tutti.modules.mitglieder.access import account_scope, maintainable_people
from tutti.modules.mitglieder.changes import note_change
from tutti.modules.mitglieder.consents import ConsentRow, consent_rows, set_consents
from tutti.modules.mitglieder.fields import FieldValueRow, sheet_values
from tutti.modules.mitglieder.history import PERSON_KIND
from tutti.modules.mitglieder.people import MAX_CONTACTS, RegisterPersonError, clean_contact
from tutti.modules.mitglieder.register import is_minor

# The address columns a member may change
ADDRESS_FIELDS = ("street", "postal_code", "city", "district", "country")
# Contact columns that count as "Kontakt" when they change; ``sharing`` is its own part
CONTACT_VALUE_FIELDS = ("kind", "scope", "value", "remark")


@dataclass(frozen=True)
class OwnMandate:
    """A SEPA mandate the member gave to a further legal entity of the club (#1391).

    :param legal_entity: Its name.
    :param mandate_date: Day the mandate was signed.
    :param mandate_state: Whether it holds today.
    """

    legal_entity: str
    mandate_date: date | None
    mandate_state: fees.MandateState


@dataclass(frozen=True)
class OwnBank:
    """The bank data a member sees of themselves, without what only the treasurer needs.

    :param payment_method: How the member pays.
    :param iban_hint: Country and last four digits, empty without an IBAN.
    :param holder_name: Account holder as entered; whether that is a person of the card index is
        not said, their record is not the member's business.
    :param mandate_date: Day the SEPA mandate for the club itself was signed.
    :param mandate_state: Whether that mandate holds today.
    :param mandates: The mandates for further legal entities, by name.
    :param club: Name of the club where a mandate for somebody else has to be told from its own,
        else empty.
    """

    payment_method: PaymentMethod
    iban_hint: str
    holder_name: str
    mandate_date: date | None
    mandate_state: fees.MandateState
    mandates: tuple[OwnMandate, ...] = ()
    club: str = ""


@dataclass
class OwnSheet:
    """What "Meine Daten" shows.

    :param person: The own record; the memo is not part of what the pages and the API show.
    :param contacts: The contacts in the stored order.
    :param consents: All four consents, also those never set.
    :param bank: The masked bank data (``own_bank``), ``None`` for none and for a minor.
    :param bank_shown: Whether the sheet has a section for bank data at all (``bank_shown``).
    :param photo: The photo of the card index or the profile picture, ``None`` without one (#716).
    :param fields: The custom fields with the visibility ``lesen`` and their values, read only.
    """

    person: RegisterPerson
    contacts: list[RegisterContact]
    consents: list[ConsentRow]
    bank: OwnBank | None
    photo: photos.PhotoView | None
    fields: list[FieldValueRow]
    bank_shown: bool


def bank_shown(user: User, person: RegisterPerson) -> bool:
    """Tells whether a sheet may say anything about bank data, stored or not.

    The age counts as in ``maintainable_people``: a person without a birth date is no minor, so
    their own sheet shows the bank data.

    :param user: Who opened the sheet.
    :param person: The person of the sheet.
    :return: ``True`` for the member themselves unless they are a minor today.
    """
    return person.user_id == user.id and not is_minor(person)


def own_bank(db: Session, user: User, person: RegisterPerson) -> OwnBank | None:
    """Reads the bank data of a sheet for the member it belongs to, the IBAN only masked.

    The hint is stored beside the encrypted IBAN, so nothing is decrypted here and a server
    without ``DATA_ENCRYPTION_KEY`` answers the same.

    :param db: Database session.
    :param user: Who opened the sheet.
    :param person: The person of the sheet.
    :return: The data, ``None`` when nothing is stored and always when ``bank_shown`` says no.
    """
    if not bank_shown(user, person):
        return None
    row = fees.get_bank(db, person)
    if row is None:
        return None
    further = fee_entities.further_mandates(db, [person.id])[person.id]
    club, *others = fee_entities.entities(db, person.account_id)
    mandates = tuple(
        OwnMandate(each.name, further[each.id].mandate_date, fees.mandate_state(further[each.id]))
        for each in others
        if each.id in further
    )
    return OwnBank(
        payment_method=row.payment_method,
        iban_hint=row.iban_hint if row.iban_token else "",
        holder_name=row.holder_name,
        mandate_date=row.mandate_date,
        mandate_state=fees.mandate_state(row),
        mandates=mandates,
        club=club.name if mandates else "",
    )


def own_person(db: Session, ctx: GroupContext) -> RegisterPerson:
    """Finds the record the user maintains in the club of the group.

    :param db: Database session.
    :param ctx: Group context with ``mitglieder.selbst``.
    :return: The own record.
    :raises RegisterPersonError: 404 when the login is linked to no record, for a user who
        belongs to the club only as an app admin or service user, too.
    """
    people = maintainable_people(db, ctx.user, account_scope(ctx))
    if not people:
        raise RegisterPersonError("", 404)
    return people[0]


def maintained_people(db: Session, ctx: GroupContext) -> list[RegisterPerson]:
    """Lists the records the user maintains in the club of the group: the own one, then children.

    :param db: Database session.
    :param ctx: Group context with ``mitglieder.selbst``.
    :return: The records, the own one first; empty without a linked record.
    """
    return maintainable_people(db, ctx.user, account_scope(ctx))


def maintained_person(
    db: Session, ctx: GroupContext, person_id: uuid.UUID | None
) -> RegisterPerson:
    """Finds the record a request of "Meine Daten" works on.

    :param db: Database session.
    :param ctx: Group context with ``mitglieder.selbst``.
    :param person_id: Id from the path of a request for a maintained child, ``None`` for the own
        record.
    :return: The own record, or the record named when the user maintains it (also the own one).
    :raises RegisterPersonError: 404 for a person the user does not maintain (a stranger, a child
        who is of age now or has a login, one whose guardian somebody else is) and for a user
        without a linked record.
    """
    if person_id is None:
        return own_person(db, ctx)
    for person in maintained_people(db, ctx):
        if person.id == person_id:
            return person
    raise RegisterPersonError("", 404)


def own_sheet(db: Session, user: User, person: RegisterPerson) -> OwnSheet:
    """Loads what the own sheet shows.

    :param db: Database session.
    :param user: Who opened the sheet.
    :param person: The own record or the one of a maintained child.
    :return: The sheet.
    """
    contacts = list(
        db.scalars(
            select(RegisterContact)
            .where(RegisterContact.person_id == person.id)
            .order_by(RegisterContact.position, RegisterContact.id)
        )
    )
    return OwnSheet(
        person,
        contacts,
        consent_rows(db, person),
        own_bank(db, user, person),
        photos.photo_view(db, person, sees_all=True),
        sheet_values(db, person, include_restricted=False),
        bank_shown(user, person),
    )


def own_contact(db: Session, person: RegisterPerson, contact_id: uuid.UUID) -> RegisterContact:
    """Loads a contact of the own record.

    :param db: Database session.
    :param person: The own record.
    :param contact_id: Id of the contact.
    :return: The contact.
    :raises RegisterPersonError: 404 for an unknown contact or one of another person.
    """
    contact = db.get(RegisterContact, contact_id)
    if contact is None or contact.person_id != person.id:
        raise RegisterPersonError("", 404)
    return contact


def _record(
    db: Session, ctx: GroupContext, person: RegisterPerson, field: str, part: ChangeGroup
) -> None:
    """Writes the event of a self change (field name only) and the notice for the keeper.

    :param db: Database session.
    :param ctx: Group context of the request.
    :param person: The own record.
    :param field: Key of the changed field in ``history.PERSON_FIELDS``, a sensitive one.
    :param part: The part the notice names.
    """
    record_event(
        db,
        group_id=ctx.group.id,
        kind=PERSON_KIND,
        object_id=person.id,
        event="updated",
        data={field: [None, None]},
    )
    note_change(db, person, part, ctx.user.id)


def update_address(
    db: Session, ctx: GroupContext, person: RegisterPerson, changes: Mapping[str, Any]
) -> bool:
    """Changes the address of the own record.

    :param db: Database session; flushed, not committed.
    :param ctx: Group context of the request.
    :param person: The own record.
    :param changes: Any of ``ADDRESS_FIELDS``; other keys are not taken. ``None`` empties a field.
    :return: ``True`` when something changed (then history and notice were written).
    :raises RegisterPersonError: 422 for a text that is too long.
    """
    columns = RegisterPerson.__table__.c
    cleaned: dict[str, str] = {}
    for name in ADDRESS_FIELDS:
        if name not in changes:
            continue
        text = (changes[name] or "").strip()
        limit = columns[name].type.length
        if len(text) > limit:
            raise RegisterPersonError(
                _("Der Text ist zu lang (höchstens %(max)d Zeichen).") % {"max": limit},
                422,
                field=name,
            )
        cleaned[name] = text
    changed = False
    for name, text in cleaned.items():
        if getattr(person, name) != text:
            setattr(person, name, text)
            changed = True
    if changed:
        db.flush()
        _record(db, ctx, person, "address", ChangeGroup.ADDRESS)
    return changed


def add_contact(
    db: Session, ctx: GroupContext, person: RegisterPerson, entry: Mapping[str, Any]
) -> RegisterContact:
    """Adds a contact to the own record, at the end of the list.

    :param db: Database session; flushed, not committed.
    :param ctx: Group context of the request.
    :param person: The own record.
    :param entry: ``kind``, ``value`` and optionally ``scope``, ``remark``, ``sharing``.
    :return: The new contact.
    :raises RegisterPersonError: 422 for bad input or when the person has too many contacts.
    """
    existing = list(
        db.scalars(select(RegisterContact.position).where(RegisterContact.person_id == person.id))
    )
    if len(existing) >= MAX_CONTACTS:
        raise coded(
            RegisterPersonError(
                _("Höchstens %(max)d Kontakte je Person.") % {"max": MAX_CONTACTS}, 422
            ),
            "limit_reached",
        )
    clean = clean_contact(entry)
    contact = RegisterContact(
        person_id=person.id, position=(max(existing) + 1) if existing else 0, **clean
    )
    db.add(contact)
    db.flush()
    _record(db, ctx, person, "contacts", ChangeGroup.CONTACT)
    if contact.sharing.value != "intern":
        # A new contact that is passed on from the start is a sharing decision as well
        _record(db, ctx, person, "contact_sharing", ChangeGroup.SHARING)
    return contact


def update_contact(
    db: Session,
    ctx: GroupContext,
    person: RegisterPerson,
    contact: RegisterContact,
    changes: Mapping[str, Any],
) -> bool:
    """Changes a contact of the own record; keys left out stay.

    :param db: Database session; flushed, not committed.
    :param ctx: Group context of the request.
    :param person: The own record.
    :param contact: One of its contacts.
    :param changes: Any of ``kind``, ``scope``, ``value``, ``remark``, ``sharing``.
    :return: ``True`` when something changed.
    :raises RegisterPersonError: 422 for bad input.
    """
    merged = {
        "kind": contact.kind,
        "scope": contact.scope,
        "value": contact.value,
        "remark": contact.remark,
        "sharing": contact.sharing,
        **{
            key: value
            for key, value in changes.items()
            if key in (*CONTACT_VALUE_FIELDS, "sharing")
        },
    }
    clean = clean_contact(merged)
    value_changed = any(getattr(contact, name) != clean[name] for name in CONTACT_VALUE_FIELDS)
    sharing_changed = contact.sharing != clean["sharing"]
    for name, value in clean.items():
        setattr(contact, name, value)
    if value_changed or sharing_changed:
        db.flush()
    if value_changed:
        _record(db, ctx, person, "contacts", ChangeGroup.CONTACT)
    if sharing_changed:
        _record(db, ctx, person, "contact_sharing", ChangeGroup.SHARING)
    return value_changed or sharing_changed


def delete_contact(
    db: Session, ctx: GroupContext, person: RegisterPerson, contact: RegisterContact
) -> None:
    """Deletes a contact of the own record.

    :param db: Database session; flushed, not committed.
    :param ctx: Group context of the request.
    :param person: The own record.
    :param contact: One of its contacts.
    """
    db.delete(contact)
    db.flush()
    _record(db, ctx, person, "contacts", ChangeGroup.CONTACT)


def update_consents(
    db: Session,
    ctx: GroupContext,
    person: RegisterPerson,
    changes: Mapping[ConsentKind, bool],
) -> list[ConsentKind]:
    """Sets consents on the own sheet; the keeper gets a notice.

    :param db: Database session; flushed, not committed.
    :param ctx: Group context of the request.
    :param person: The own record.
    :param changes: The new state per consent.
    :return: The consents that changed.
    """
    return set_consents(db, ctx, person, changes, by_member=True)


def update_photo(
    db: Session, settings: Settings, ctx: GroupContext, person: RegisterPerson, content: bytes
) -> None:
    """Stores a new photo of the own record; the keeper gets the notice "Foto".

    :param db: Database session; flushed, not committed.
    :param settings: Settings naming the file store and the quotas.
    :param ctx: Group context of the request.
    :param person: The own record.
    :param content: The uploaded bytes.
    :raises RejectedUploadError: When the file is no usable picture.
    :raises QuotaExceededError: When the storage of the account is full.
    """
    photos.set_photo(db, settings, ctx, person, content, by_member=True)


def remove_photo(
    db: Session, settings: Settings, ctx: GroupContext, person: RegisterPerson
) -> bool:
    """Removes the photo of the own record; the keeper gets the notice "Foto".

    :param db: Database session; flushed, not committed.
    :param settings: Settings naming the file store.
    :param ctx: Group context of the request.
    :param person: The own record.
    :return: ``True`` when there was a photo.
    """
    return photos.delete_photo(db, settings, ctx, person, by_member=True)
