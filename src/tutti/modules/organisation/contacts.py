# SPDX-License-Identifier: AGPL-3.0-or-later
"""Contacts of a group and their links to projects (#449): the only place writing them.

Decision of 05.12.2026: suppliers, authorities, artists and the drinks trade are kept once for the
whole group (name, company, phone, email, note) and linked to a project with their role there,
e.g. "Liefert Getränke". Phone, email and note are personal data of third parties: only members
with ``organisation.helfer`` see and maintain them (``may_see_details``); whoever may read the
plans sees name, company and role. Linking needs ``organisation.schreiben`` only, the choice
shows names and companies.

Deleting a contact anonymises its links: the role stays in the old projects, the contact is gone
(``contact_id`` empty, the pages say "Kontakt gelöscht"). Last year's project hands its links to
the new one with ``copy_links`` ("Nächstes Mal planen", #448); links of deleted contacts are not
copied.

Objects are loaded restricted to the group (``*_in_group``); an id of another group raises
``LookupError``, input that breaks a rule ``PlanningError``.
"""

import re
import uuid
from collections.abc import Iterable
from dataclasses import dataclass

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from tutti.i18n import N_, _
from tutti.models import Group, PlanningContact, PlanningContactLink, PlanningProject
from tutti.modules.organisation.access import HELPERS
from tutti.modules.organisation.service import MAX_DESCRIPTION, MAX_NAME, PlanningError

MAX_PHONE = 50
MAX_EMAIL = 254
# A plain check only: one @, something before and a dot after; mail is never sent from here
EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
# Characters a phone number may hold: digits, +, spaces, slashes, dashes, brackets
PHONE = re.compile(r"^[0-9+()/\-. ]+$")
# Shown for a contact that was deleted; translated where it is shown
DELETED = N_("Kontakt gelöscht")


@dataclass(frozen=True)
class ContactValues:
    """Values of a contact as entered.

    :param name: Name of the person or the place, required.
    :param company: Company or authority.
    :param phone: Phone number.
    :param email: Email address.
    :param note: Free note, e.g. opening hours or what was agreed last time.
    """

    name: str
    company: str | None = None
    phone: str | None = None
    email: str | None = None
    note: str | None = None


@dataclass(frozen=True)
class LinkRow:
    """A contact link of a project as the pages and the API show it.

    :param link: The link.
    :param contact: The contact, ``None`` when it was deleted.
    """

    link: PlanningContactLink
    contact: PlanningContact | None

    @property
    def name(self) -> str:
        """Name of the contact, or the note that it was deleted.

        :return: The name.
        """
        return self.contact.name if self.contact is not None else _(DELETED)


def may_see_details(permissions: Iterable[str]) -> bool:
    """Tells whether a member sees phone, email and note of contacts.

    :param permissions: Permissions of the member in the group.
    :return: ``True`` with ``organisation.helfer``.
    """
    return HELPERS in permissions


def _text(value: str | None, field: str, label: str, limit: int) -> str | None:
    """Trims a text and checks its length.

    :param value: Entered text.
    :param field: Form field for the message.
    :param label: German name of the field.
    :param limit: Most characters.
    :return: The text, ``None`` when empty.
    :raises PlanningError: when it is too long.
    """
    trimmed = (value or "").replace("\r\n", "\n").strip()
    if len(trimmed) > limit:
        raise PlanningError(
            _("{label} darf höchstens {limit} Zeichen lang sein.").format(label=label, limit=limit),
            field,
        )
    return trimmed or None


# --- Contacts -------------------------------------------------------------------------------


def contact_in_group(db: Session, group: Group, contact_id: uuid.UUID) -> PlanningContact:
    """Loads a contact of the group.

    :param db: Database session.
    :param group: Group of the request.
    :param contact_id: Id of the contact.
    :return: The contact.
    :raises LookupError: when it does not exist in this group.
    """
    contact = db.get(PlanningContact, contact_id)
    if contact is None or contact.group_id != group.id:
        raise LookupError(contact_id)
    return contact


def contacts(db: Session, group: Group, query: str = "") -> list[PlanningContact]:
    """Lists the contacts of a group by name, optionally searched.

    :param db: Database session.
    :param group: The group.
    :param query: Text searched in name and company, empty for all.
    :return: The contacts by name.
    """
    statement = select(PlanningContact).where(PlanningContact.group_id == group.id)
    text = query.strip()
    if text:
        statement = statement.where(
            PlanningContact.name.icontains(text, autoescape=True)
            | PlanningContact.company.icontains(text, autoescape=True)
        )
    return list(
        db.scalars(statement.order_by(func.lower(PlanningContact.name), PlanningContact.id))
    )


def _apply_contact(contact: PlanningContact, values: ContactValues) -> None:
    """Checks the values of a contact and writes them into it.

    :param contact: The contact to fill.
    :param values: Entered values.
    :raises PlanningError: when a value breaks a rule.
    """
    name = _text(values.name, "name", _("Der Name"), MAX_NAME)
    if name is None:
        raise PlanningError(_("{label} fehlt.").format(label=_("Der Name")), "name")
    phone = _text(values.phone, "phone", _("Die Telefonnummer"), MAX_PHONE)
    if phone is not None and not PHONE.match(phone):
        raise PlanningError(_("Bitte eine Telefonnummer aus Ziffern eingeben."), "phone")
    email = _text(values.email, "email", _("Die E-Mail-Adresse"), MAX_EMAIL)
    if email is not None and not EMAIL.match(email):
        raise PlanningError(_("Bitte eine gültige E-Mail-Adresse eingeben."), "email")
    contact.name = name
    contact.company = _text(values.company, "company", _("Die Firma"), MAX_NAME)
    contact.phone = phone
    contact.email = email
    contact.note = _text(values.note, "note", _("Die Notiz"), MAX_DESCRIPTION)


def create_contact(db: Session, group: Group, values: ContactValues) -> PlanningContact:
    """Adds a contact to the group.

    :param db: Database session, the caller commits.
    :param group: Group of the request.
    :param values: Entered values.
    :return: The new contact, flushed.
    :raises PlanningError: when a value breaks a rule.
    """
    contact = PlanningContact(id=uuid.uuid4(), group_id=group.id)
    _apply_contact(contact, values)
    db.add(contact)
    db.flush()
    return contact


def update_contact(db: Session, contact: PlanningContact, values: ContactValues) -> PlanningContact:
    """Changes a contact; every project linked to it shows the new values.

    :param db: Database session, the caller commits.
    :param contact: The contact, loaded with ``contact_in_group``.
    :param values: Entered values.
    :return: The contact, flushed.
    :raises PlanningError: when a value breaks a rule.
    """
    _apply_contact(contact, values)
    db.flush()
    return contact


def delete_contact(db: Session, contact: PlanningContact) -> int:
    """Deletes a contact and anonymises its links: the roles stay in the projects.

    The links are emptied through the session, so they get a new change number for the sync.

    :param db: Database session, the caller commits.
    :param contact: The contact, loaded with ``contact_in_group``.
    :return: How many links were anonymised.
    """
    links = list(
        db.scalars(select(PlanningContactLink).where(PlanningContactLink.contact_id == contact.id))
    )
    for link in links:
        link.contact_id = None
    db.flush()
    db.delete(contact)
    db.flush()
    return len(links)


def link_counts(db: Session, group: Group) -> dict[uuid.UUID, int]:
    """Counts in how many project links each contact of a group appears.

    :param db: Database session.
    :param group: The group.
    :return: Number of links by contact; contacts without one are missing.
    """
    rows = db.execute(
        select(PlanningContactLink.contact_id, func.count())
        .where(
            PlanningContactLink.group_id == group.id, PlanningContactLink.contact_id.is_not(None)
        )
        .group_by(PlanningContactLink.contact_id)
    ).all()
    return {row[0]: row[1] for row in rows}


def projects_of_contact(
    db: Session, contact: PlanningContact
) -> list[tuple[PlanningProject, str | None]]:
    """Lists the projects a contact is linked to, with the role there.

    :param db: Database session.
    :param contact: The contact.
    :return: Project and role, the newest project first.
    """
    rows = db.execute(
        select(PlanningProject, PlanningContactLink.role)
        .join(PlanningContactLink, PlanningContactLink.project_id == PlanningProject.id)
        .where(PlanningContactLink.contact_id == contact.id)
        .order_by(PlanningProject.created_at.desc(), PlanningProject.id.desc())
    ).all()
    return [(row[0], row[1]) for row in rows]


# --- Links ----------------------------------------------------------------------------------


def link_in_group(db: Session, group: Group, link_id: uuid.UUID) -> PlanningContactLink:
    """Loads a contact link of the group.

    :param db: Database session.
    :param group: Group of the request.
    :param link_id: Id of the link.
    :return: The link.
    :raises LookupError: when it does not exist in this group.
    """
    link = db.get(PlanningContactLink, link_id)
    if link is None or link.group_id != group.id:
        raise LookupError(link_id)
    return link


def project_links(db: Session, project: PlanningProject) -> list[LinkRow]:
    """Lists the contacts of a project with their roles, by name; deleted contacts last.

    :param db: Database session.
    :param project: The project.
    :return: The links with their contacts.
    """
    rows = db.execute(
        select(PlanningContactLink, PlanningContact)
        .outerjoin(PlanningContact, PlanningContact.id == PlanningContactLink.contact_id)
        .where(PlanningContactLink.project_id == project.id)
        .order_by(
            PlanningContact.id.is_(None),
            func.lower(PlanningContact.name),
            PlanningContactLink.created_at,
            PlanningContactLink.id,
        )
    ).all()
    return [LinkRow(row[0], row[1]) for row in rows]


def link_contact(
    db: Session,
    group: Group,
    project: PlanningProject,
    contact_id: uuid.UUID | None,
    role: str | None,
) -> PlanningContactLink:
    """Links a contact of the group to a project with a role.

    The same contact may appear more than once with different roles.

    :param db: Database session, the caller commits.
    :param group: Group of the request.
    :param project: The project, loaded with ``project_in_group``.
    :param contact_id: The contact.
    :param role: Role in the project, e.g. "Liefert Getränke".
    :return: The new link, flushed.
    :raises PlanningError: without a contact of the group or with a role that is too long.
    """
    if contact_id is None:
        raise PlanningError(_("Bitte einen Kontakt wählen."), "contact_id")
    try:
        contact = contact_in_group(db, group, contact_id)
    except LookupError:
        raise PlanningError(
            _("Diesen Kontakt gibt es in der Gruppe nicht."), "contact_id"
        ) from None
    link = PlanningContactLink(
        id=uuid.uuid4(),
        group_id=group.id,
        project_id=project.id,
        contact_id=contact.id,
        role=_text(role, "role", _("Die Rolle"), MAX_NAME),
    )
    db.add(link)
    db.flush()
    return link


def update_link(db: Session, link: PlanningContactLink, role: str | None) -> PlanningContactLink:
    """Changes the role of a contact in a project.

    :param db: Database session, the caller commits.
    :param link: The link, loaded with ``link_in_group``.
    :param role: The new role, empty for none.
    :return: The link, flushed.
    :raises PlanningError: when the role is too long.
    """
    link.role = _text(role, "role", _("Die Rolle"), MAX_NAME)
    db.flush()
    return link


def unlink(db: Session, link: PlanningContactLink) -> None:
    """Removes a contact from a project; the contact itself stays.

    :param db: Database session, the caller commits.
    :param link: The link, loaded with ``link_in_group``.
    """
    db.delete(link)
    db.flush()


def copy_links(
    db: Session, source: PlanningProject, target: PlanningProject
) -> list[PlanningContactLink]:
    """Copies the contact links of a project into another, for "Nächstes Mal planen" (#448).

    Links of deleted contacts are not copied, a link the target already has (same contact and
    role) neither.

    :param db: Database session, the caller commits.
    :param source: Last year's project.
    :param target: The new project of the same group.
    :return: The new links, flushed.
    :raises PlanningError: when the projects belong to different groups.
    """
    if source.group_id != target.group_id:
        raise PlanningError(_("Kontakte lassen sich nur innerhalb der Gruppe übernehmen."))
    present = {
        (row.link.contact_id, row.link.role) for row in project_links(db, target) if row.contact
    }
    copied: list[PlanningContactLink] = []
    for row in project_links(db, source):
        key = (row.link.contact_id, row.link.role)
        if row.contact is None or key in present:
            continue
        present.add(key)
        link = PlanningContactLink(
            id=uuid.uuid4(),
            group_id=target.group_id,
            project_id=target.id,
            contact_id=row.link.contact_id,
            role=row.link.role,
        )
        db.add(link)
        copied.append(link)
    db.flush()
    return copied
