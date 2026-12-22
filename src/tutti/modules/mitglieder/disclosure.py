# SPDX-License-Identifier: AGPL-3.0-or-later
"""Information on the stored data of a person ("Auskunft", #724, part 3).

Everything the club stores about one person of the card index: master data, contacts, the
histories, honours, qualifications, relations, consents, custom fields, and what other modules
hold that points at the person (loans, helper requests and shifts), plus the change history of
the master sheet. Bank data and fees only come with ``mitglieder.beitraege``, and then the bank
data only as the hint of the IBAN (the whole number is never put into a file). The result is a
list of sections of rows, each row a list of (key, label, text); ``as_json`` and ``as_pages``
turn it into the JSON file and into pages of the print design. The module decides nothing about
rights: the routes check them and pass ``with_fees``.
"""

import uuid
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from tutti.i18n import _, format_day
from tutti.models import (
    Group,
    Loan,
    Membership,
    ObjectEvent,
    PlanningPerson,
    PlanningProject,
    PlanningRequest,
    PlanningShift,
    PlanningShiftAssignment,
    PlanningShiftDay,
    RegisterAccessLink,
    RegisterBankAccount,
    RegisterConsent,
    RegisterFeeKind,
    RegisterField,
    RegisterFieldValue,
    RegisterHonour,
    RegisterPerson,
    RegisterPersonFee,
    RegisterPersonHonour,
    RegisterPersonQualification,
    RegisterRelation,
    RegisterTeacher,
    RegisterValue,
)
from tutti.modules.mitglieder.history import PERSON_HISTORY_KIND, PERSON_KIND
from tutti.modules.mitglieder.people import display_name, person_sheet

Row = tuple[tuple[str, str, str], ...]


@dataclass(frozen=True)
class Section:
    """One block of the information.

    :param key: Stable key, the name in the JSON file.
    :param title: German title for the pages.
    :param rows: The entries; each is a tuple of (key, label, text).
    """

    key: str
    title: str
    rows: tuple[Row, ...]


def _text(value: Any) -> str:
    """Writes a stored value as text.

    :param value: A date, time stamp, boolean, number or text.
    :return: Text; empty for ``None``.
    """
    if value is None:
        return ""
    if isinstance(value, datetime):
        return value.isoformat(timespec="minutes")
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, bool):
        return _("ja") if value else _("nein")
    return str(value)


def _row(*items: tuple[str, str, Any]) -> Row:
    """Builds a row and drops the empty items.

    :param items: (key, label, value) triples.
    :return: The row without the items that have no value.
    """
    return tuple((key, label, _text(value)) for key, label, value in items if _text(value))


def _names(db: Session, model: Any, ids: set[uuid.UUID]) -> dict[uuid.UUID, str]:
    """Reads the names of some rows.

    :param db: Database session.
    :param model: A model with ``id`` and ``name``.
    :param ids: The ids.
    :return: Name by id.
    """
    if not ids:
        return {}
    return {row.id: row.name for row in db.scalars(select(model).where(model.id.in_(ids)))}


def _master(person: RegisterPerson) -> Row:
    """Lists the master data of a person.

    :param person: The person.
    :return: One row of everything stored in the record, the memo included.
    """
    return _row(
        ("member_number", _("Mitgliedsnummer"), person.member_number),
        ("salutation", _("Anrede"), person.salutation),
        ("first_name", _("Vorname"), person.first_name),
        ("last_name", _("Nachname"), person.last_name),
        ("birth_name", _("Geburtsname"), person.birth_name),
        ("birth_date", _("Geboren"), person.birth_date),
        ("birth_place", _("Geburtsort"), person.birth_place),
        ("marital_status", _("Familienstand"), person.marital_status),
        ("wedding_date", _("Hochzeit"), person.wedding_date),
        ("occupation", _("Beruf"), person.occupation),
        ("street", _("Straße"), person.street),
        ("postal_code", _("PLZ"), person.postal_code),
        ("city", _("Ort"), person.city),
        ("district", _("Ortsteil"), person.district),
        ("country", _("Land"), person.country),
        ("remark", _("Bemerkung"), person.remark),
        ("memo", _("Notiz"), person.memo),
        ("gema_free", _("GEMA-befreit"), person.gema_free),
        ("created_at", _("Angelegt am"), person.created_at),
        ("erased_on", _("Daten gelöscht am"), person.erased_on),
    )


def collect(
    db: Session, account_id: uuid.UUID, person_id: uuid.UUID, *, with_fees: bool
) -> tuple[RegisterPerson, tuple[Section, ...]]:
    """Gathers everything stored about a person.

    :param db: Database session.
    :param account_id: The club.
    :param person_id: The person.
    :param with_fees: Whether fees and the bank hint are included (``mitglieder.beitraege``).
    :return: The person and the sections; empty sections are left out.
    :raises RegisterPersonError: 404 for a person of another club.
    """
    sheet = person_sheet(db, account_id, person_id)
    person = sheet.person
    sections: list[Section] = [Section("master", _("Stammdaten"), (_master(person),))]
    sections.append(
        Section(
            "contacts",
            _("Kontakte"),
            tuple(
                _row(
                    ("kind", _("Art"), c.kind),
                    ("scope", _("Bereich"), c.scope),
                    ("value", _("Wert"), c.value),
                    ("sharing", _("Weitergabe"), c.sharing),
                    ("remark", _("Bemerkung"), c.remark),
                )
                for c in sheet.contacts
            ),
        )
    )
    for key, title, rows in (
        ("statuses", _("Status"), sheet.statuses),
        ("areas", _("Bereiche"), sheet.areas),
        ("functions", _("Funktionen"), sheet.functions),
    ):
        sections.append(
            Section(
                key,
                title,
                tuple(
                    _row(
                        ("name", _("Name"), r.name),
                        ("valid_from", _("Von"), r.valid_from),
                        ("valid_to", _("Bis"), r.valid_to),
                        ("remark", _("Bemerkung"), r.remark),
                    )
                    for r in rows
                ),
            )
        )
    sections.append(
        Section(
            "instruments",
            _("Instrumente"),
            tuple(
                _row(
                    ("name", _("Name"), i.name),
                    ("rank", _("Rang"), i.rank),
                    ("valid_from", _("Von"), i.valid_from),
                    ("valid_to", _("Bis"), i.valid_to),
                    ("remark", _("Bemerkung"), i.remark),
                )
                for i in sheet.instruments
            ),
        )
    )
    sections.extend(_register_sections(db, account_id, person, with_fees))
    sections.extend(_other_modules(db, account_id, person))
    sections.append(_history(db, person))
    return person, tuple(s for s in sections if s.rows)


def _register_sections(
    db: Session, account_id: uuid.UUID, person: RegisterPerson, with_fees: bool
) -> list[Section]:
    """Gathers what the card index itself holds besides the master sheet.

    :param db: Database session.
    :param account_id: The club.
    :param person: The person.
    :param with_fees: Whether fees and the bank hint are included.
    :return: The sections.
    """
    out: list[Section] = []
    honours = db.scalars(
        select(RegisterPersonHonour).where(RegisterPersonHonour.person_id == person.id)
    ).all()
    names = _names(db, RegisterHonour, {h.honour_id for h in honours})
    out.append(
        Section(
            "honours",
            _("Ehrungen"),
            tuple(
                _row(
                    ("name", _("Ehrung"), names.get(h.honour_id, "")),
                    ("state", _("Stand"), h.state.value),
                    ("year", _("Jahr"), h.year),
                    ("awarded_on", _("Verliehen am"), h.awarded_on),
                    ("occasion", _("Anlass"), h.occasion),
                    ("remark", _("Bemerkung"), h.remark),
                )
                for h in honours
            ),
        )
    )
    quals = db.scalars(
        select(RegisterPersonQualification).where(
            RegisterPersonQualification.person_id == person.id
        )
    ).all()
    kinds = _names(db, RegisterValue, {q.kind_value_id for q in quals})
    out.append(
        Section(
            "qualifications",
            _("Qualifikationen"),
            tuple(
                _row(
                    ("name", _("Art"), kinds.get(q.kind_value_id, "")),
                    ("obtained_on", _("Erworben am"), q.obtained_on),
                    ("valid_to", _("Gültig bis"), q.valid_to),
                    ("remark", _("Bemerkung"), q.remark),
                    ("proof", _("Nachweis"), q.proof_name),
                )
                for q in quals
            ),
        )
    )
    teacher = db.get(RegisterTeacher, person.id)
    if teacher is not None:
        out.append(
            Section(
                "teacher",
                _("Ausbilder-Angaben"),
                (
                    _row(
                        ("instruments", _("Instrumente"), teacher.instruments),
                        ("students", _("Schüler"), teacher.students),
                        ("weekly_hours", _("Wochenstunden"), teacher.weekly_hours),
                        ("hourly_rate", _("Stundensatz"), teacher.hourly_rate if with_fees else ""),
                        ("remark", _("Bemerkung"), teacher.remark),
                    ),
                ),
            )
        )
    relations = db.scalars(
        select(RegisterRelation).where(
            or_(
                RegisterRelation.person_a_id == person.id, RegisterRelation.person_b_id == person.id
            )
        )
    ).all()
    other_ids = {r.person_a_id if r.person_b_id == person.id else r.person_b_id for r in relations}
    people = {
        p.id: display_name(p)
        for p in db.scalars(select(RegisterPerson).where(RegisterPerson.id.in_(other_ids)))
    }
    kind_rows = {
        v.id: v
        for v in db.scalars(
            select(RegisterValue).where(RegisterValue.id.in_({r.kind_value_id for r in relations}))
        )
    }

    def relation_label(r: RegisterRelation) -> str:
        """Names what the other person is to this one, as the sheet shows it."""
        kind = kind_rows.get(r.kind_value_id)
        if kind is None:
            return ""
        return kind.name if r.person_a_id != person.id else (kind.reverse_name or kind.name)

    out.append(
        Section(
            "relations",
            _("Beziehungen"),
            tuple(
                _row(
                    ("kind", _("Art"), relation_label(r)),
                    (
                        "other",
                        _("Person"),
                        people.get(r.person_a_id if r.person_b_id == person.id else r.person_b_id),
                    ),
                )
                for r in relations
            ),
        )
    )
    consents = db.scalars(
        select(RegisterConsent).where(RegisterConsent.person_id == person.id)
    ).all()
    out.append(
        Section(
            "consents",
            _("Einwilligungen"),
            tuple(
                _row(
                    ("kind", _("Art"), c.kind.value),
                    ("granted", _("Erteilt"), c.granted),
                    ("changed_at", _("Geändert am"), c.changed_at),
                )
                for c in consents
            ),
        )
    )
    links = db.scalars(
        select(RegisterAccessLink).where(RegisterAccessLink.person_id == person.id)
    ).all()
    out.append(
        Section(
            "access_links",
            _("Zugangslinks"),
            tuple(
                _row(
                    ("created_at", _("Erstellt am"), link.created_at),
                    ("expires_at", _("Gültig bis"), link.expires_at),
                    ("used_at", _("Benutzt am"), link.used_at),
                    ("revoked_at", _("Widerrufen am"), link.revoked_at),
                )
                for link in links
            ),
        )
    )
    values = db.scalars(
        select(RegisterFieldValue).where(RegisterFieldValue.person_id == person.id)
    ).all()
    fields = _names(db, RegisterField, {v.field_id for v in values})
    out.append(
        Section(
            "custom_fields",
            _("Eigene Felder"),
            tuple(
                _row(("name", _("Feld"), fields.get(v.field_id, "")), ("value", _("Wert"), v.value))
                for v in values
            ),
        )
    )
    if with_fees:
        fees = db.scalars(
            select(RegisterPersonFee).where(RegisterPersonFee.person_id == person.id)
        ).all()
        fee_names = _names(db, RegisterFeeKind, {f.fee_kind_id for f in fees})
        out.append(
            Section(
                "fees",
                _("Beiträge"),
                tuple(
                    _row(
                        ("name", _("Beitragsart"), fee_names.get(f.fee_kind_id, "")),
                        ("valid_from", _("Von"), f.valid_from),
                        ("valid_to", _("Bis"), f.valid_to),
                        ("amount", _("Betrag"), f.amount),
                        ("exempt", _("Befreit"), f.exempt),
                        ("remark", _("Bemerkung"), f.remark),
                    )
                    for f in fees
                ),
            )
        )
        bank = db.get(RegisterBankAccount, person.id)
        if bank is not None:
            out.append(
                Section(
                    "bank",
                    _("Bankdaten"),
                    (
                        _row(
                            ("payment_method", _("Zahlungsart"), bank.payment_method.value),
                            ("iban", _("IBAN (gekürzt)"), bank.iban_hint),
                            ("holder_name", _("Kontoinhaber"), bank.holder_name),
                            ("mandate_reference", _("Mandatsreferenz"), bank.mandate_reference),
                            ("mandate_date", _("Mandat vom"), bank.mandate_date),
                            ("bic", _("BIC"), bank.bic),
                            ("mandate_first_used", _("Erste Lastschrift"), bank.mandate_first_used),
                            ("mandate_last_used", _("Letzte Lastschrift"), bank.mandate_last_used),
                        ),
                    ),
                )
            )
    return out


def _other_modules(db: Session, account_id: uuid.UUID, person: RegisterPerson) -> list[Section]:
    """Gathers what other modules hold that points at the person.

    :param db: Database session.
    :param account_id: The club; only its groups are looked at.
    :param person: The person.
    :return: Sections for loans, helper requests and shifts.
    """
    groups = {g.id: g.name for g in db.scalars(select(Group).where(Group.account_id == account_id))}
    who = [Loan.recipient_register_person_id == person.id]
    if person.user_id is not None:
        who.append(
            Loan.recipient_membership_id.in_(
                select(Membership.id).where(Membership.user_id == person.user_id)
            )
        )
    loans = db.scalars(
        select(Loan).where(Loan.group_id.in_(groups), or_(*who)).order_by(Loan.issued_on.desc())
    ).all()
    out = [
        Section(
            "loans",
            _("Ausleihen"),
            tuple(
                _row(
                    ("group", _("Gruppe"), groups.get(loan.group_id, "")),
                    ("object", _("Gegenstand"), loan.kind),
                    ("issued_on", _("Ausgegeben am"), loan.issued_on),
                    ("due_on", _("Fällig am"), loan.due_on),
                    ("returned_on", _("Zurück am"), loan.returned_on),
                    ("quantity", _("Menge"), loan.quantity),
                    ("recipient_contact", _("Kontakt"), loan.recipient_contact),
                    ("note", _("Notiz"), loan.note),
                    ("confirmed_at", _("Empfang bestätigt am"), loan.confirmed_at),
                    ("confirmed_terms", _("Bestätigte Bedingungen"), loan.confirmed_terms),
                )
                for loan in loans
            ),
        )
    ]
    helpers = db.scalars(
        select(PlanningPerson).where(
            PlanningPerson.register_person_id == person.id, PlanningPerson.group_id.in_(groups)
        )
    ).all()
    helper_ids = {h.id for h in helpers}
    if not helper_ids:
        return out
    out.append(
        Section(
            "helpers",
            _("Helferkartei"),
            tuple(
                _row(
                    ("group", _("Gruppe"), groups.get(h.group_id, "")),
                    ("phone", _("Telefon"), h.phone),
                    ("email", _("E-Mail"), h.email),
                    ("circle", _("Kreis"), h.circle),
                    ("affiliation", _("Herkunft"), h.affiliation),
                    ("note", _("Notiz"), h.note),
                )
                for h in helpers
            ),
        )
    )
    requests = db.execute(
        select(PlanningRequest, PlanningProject.name)
        .join(PlanningProject, PlanningProject.id == PlanningRequest.project_id)
        .where(PlanningRequest.person_id.in_(helper_ids), PlanningRequest.group_id.in_(groups))
        .order_by(PlanningRequest.created_at)
    ).all()
    out.append(
        Section(
            "helper_requests",
            _("Helferanfragen"),
            tuple(
                _row(
                    ("project", _("Projekt"), name),
                    ("status", _("Antwort"), request.status.value),
                    ("requested_on", _("Angefragt am"), request.requested_on),
                    ("note", _("Notiz"), request.note),
                    ("shifts", _("Schichten"), request.shifts),
                    ("wishes", _("Wünsche"), request.wishes),
                )
                for request, name in requests
            ),
        )
    )
    shifts = db.execute(
        select(PlanningShiftAssignment, PlanningShift, PlanningShiftDay, PlanningProject.name)
        .join(PlanningShift, PlanningShift.id == PlanningShiftAssignment.shift_id)
        .join(PlanningShiftDay, PlanningShiftDay.id == PlanningShift.day_id)
        .join(PlanningProject, PlanningProject.id == PlanningShift.project_id)
        .where(PlanningShiftAssignment.person_id.in_(helper_ids))
        .order_by(PlanningShiftDay.day, PlanningShift.starts_at)
    ).all()
    out.append(
        Section(
            "helper_shifts",
            _("Helfereinsätze"),
            tuple(
                _row(
                    ("project", _("Projekt"), name),
                    ("day", _("Tag"), day.day),
                    ("starts_at", _("Beginn"), shift.starts_at.strftime("%H:%M")),
                    ("label", _("Schicht"), shift.label),
                    (
                        "ends_at",
                        _("Ende"),
                        shift.ends_at.strftime("%H:%M") if shift.ends_at else "",
                    ),
                    ("tentative", _("Vorläufig"), assignment.tentative),
                )
                for assignment, shift, day, name in shifts
            ),
        )
    )
    return out


def _history(db: Session, person: RegisterPerson) -> Section:
    """Lists the change history of the master sheet without the values of sensitive fields.

    :param db: Database session.
    :param person: The person.
    :return: One row per event: when, what and which fields changed. Values are not repeated.
    """
    events = db.scalars(
        select(ObjectEvent)
        .where(ObjectEvent.kind == PERSON_KIND, ObjectEvent.object_id == person.id)
        .order_by(ObjectEvent.occurred_at)
    ).all()
    return Section(
        "history",
        _("Verlauf der Änderungen"),
        tuple(
            _row(
                ("at", _("Zeit"), event.occurred_at),
                ("event", _("Ereignis"), PERSON_HISTORY_KIND.event_label(event.event)),
                ("by", _("Von"), event.actor_name),
                (
                    "fields",
                    _("Felder"),
                    ", ".join(
                        sorted(PERSON_HISTORY_KIND.field_label(key) for key in (event.data or {}))
                    ),
                ),
            )
            for event in events
        ),
    )


def as_json(person: RegisterPerson, sections: tuple[Section, ...]) -> dict[str, Any]:
    """Builds the JSON file.

    :param person: The person.
    :param sections: The sections from ``collect``.
    :return: ``{person_id, name, sections: {key: [{key: text}]}}``.
    """
    return {
        "person_id": str(person.id),
        "name": display_name(person),
        "sections": {
            section.key: [{key: text for key, _label, text in row} for row in section.rows]
            for section in sections
        },
    }


def _shown(text: str) -> str:
    """Writes an ISO date or time stamp the way the pages show it.

    :param text: A stored text.
    :return: ``dd.mm.yyyy`` (with the time for a time stamp) for ISO dates, else the text.
    """
    try:
        if len(text) == 10:
            return format_day(date.fromisoformat(text))
        if len(text) > 10 and text[10] == "T":
            stamp = datetime.fromisoformat(text)
            return f"{format_day(stamp.date())} {stamp:%H:%M}"
    except ValueError:
        pass
    return text


def as_facts(sections: tuple[Section, ...]) -> tuple[tuple[str, tuple[tuple[str, str], ...]], ...]:
    """Turns the sections into the (heading, facts) pairs the page writer draws.

    :param sections: The sections from ``collect``.
    :return: One pair per section; a row with several items becomes one fact per item, rows of a
        list are separated by the day-free label of their first item.
    """
    out = []
    for section in sections:
        facts: list[tuple[str, str]] = []
        for number, row in enumerate(section.rows, start=1):
            if len(section.rows) > 1:
                facts.append(
                    (
                        f"{number}.",
                        " · ".join(f"{label}: {_shown(text)}" for _k, label, text in row),
                    )
                )
            else:
                facts.extend((label, _shown(text)) for _k, label, text in row)
        out.append((section.title, tuple(facts)))
    return tuple(out)
