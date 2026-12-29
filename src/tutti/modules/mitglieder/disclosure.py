# SPDX-License-Identifier: AGPL-3.0-or-later
"""Information on the stored data of a person ("Auskunft", #724, part 3).

Everything the club stores about one person of the card index: master data, contacts, the
histories, honours, qualifications, relations, consents, custom fields, loans, and what the other
modules hand over (``ModuleSpec.disclosure``), plus the change history of the master sheet. Bank
data and fees only come with ``mitglieder.beitraege``, and then the bank data only as the hint of
the IBAN (the whole number is never put into a file); who looked at them only with
``mitglieder.protokoll``. The last section says what the file does not hold and why (#1067). The
result is a list of sections of rows, each row a list of (key, label, text); ``as_json`` and
``as_facts`` turn it into the JSON file and into pages of the print design. The routes check who
may ask at all.
"""

import uuid
from collections.abc import Callable, Mapping
from datetime import date, datetime
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from tutti.disclosure import Missing, Section, not_allowed, parts_of_modules, row
from tutti.i18n import _, format_day
from tutti.loans.erasure import loans_of
from tutti.models import (
    Group,
    Loan,
    ObjectEvent,
    RegisterAccessLink,
    RegisterBankAccess,
    RegisterBankAccount,
    RegisterChangeNotice,
    RegisterConsent,
    RegisterFeeCharge,
    RegisterFeeDebit,
    RegisterFeeKind,
    RegisterFeeRun,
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
from tutti.modules.mitglieder.access import FEES, PROTOCOL
from tutti.modules.mitglieder.elsewhere import subject_of
from tutti.modules.mitglieder.fee_entities import entity_names, further_mandates
from tutti.modules.mitglieder.history import PERSON_HISTORY_KIND, PERSON_KIND
from tutti.modules.mitglieder.people import display_name, person_sheet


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


def _master(person: RegisterPerson) -> tuple[tuple[str, str, str], ...]:
    """Lists the master data of a person.

    :param person: The person.
    :return: One row of everything stored in the record, the memo included.
    """
    return row(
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
        ("no_honours", _("Keine weiteren Ehrungen"), person.no_honours),
        ("created_at", _("Angelegt am"), person.created_at),
        ("erased_on", _("Daten gelöscht am"), person.erased_on),
    )


def collect(
    db: Session, group: Group, person_id: uuid.UUID, can: Callable[[str], bool]
) -> tuple[RegisterPerson, tuple[Section, ...]]:
    """Gathers everything stored about a person.

    :param db: Database session.
    :param group: The group the member asks from; the person is looked for in its club.
    :param person_id: The person.
    :param can: Tells whether the member has a permission in that group.
    :return: The person and the sections; empty sections are left out, the last one names what is
        missing.
    :raises RegisterPersonError: 404 for a person of another club.
    """
    account_id = group.account_id
    sheet = person_sheet(db, account_id, person_id)
    person = sheet.person
    sections: list[Section] = [Section("master", _("Stammdaten"), (_master(person),))]
    sections.append(
        Section(
            "contacts",
            _("Kontakte"),
            tuple(
                row(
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
                    row(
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
                row(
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
    sections.extend(_register_sections(db, account_id, person, can(FEES)))
    sections.append(_change_notices(db, person))
    missing: list[Missing] = []
    if not can(FEES):
        what = _("Beiträge, Bankdaten und Stundensatz als Ausbilder")
        missing.append(Missing(what, not_allowed()))
    if can(PROTOCOL):
        sections.append(_bank_log(db, person))
    else:
        missing.append(Missing(_("Zugriffe auf die Bankdaten"), not_allowed()))
    sections.append(_loans(db, account_id, person))
    subject = subject_of(group, person, can)
    for part in parts_of_modules(db, subject):
        sections.extend(part.sections)
        missing.extend(part.missing)
    sections.append(_history(db, person))
    missing.append(
        Missing(
            _("Dateien: Foto und Nachweise"), _("Sie liegen auf dem Stammblatt zum Herunterladen.")
        )
    )
    sections.append(
        Section(
            "missing",
            _("Nicht enthalten"),
            tuple(row(("what", _("Was"), m.what), ("why", _("Warum"), m.why)) for m in missing),
        )
    )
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
                row(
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
                row(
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
                    row(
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
                row(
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
                row(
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
                row(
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
                row(("name", _("Feld"), fields.get(v.field_id, "")), ("value", _("Wert"), v.value))
                for v in values
            ),
        )
    )
    if with_fees:
        fees = db.scalars(
            select(RegisterPersonFee).where(RegisterPersonFee.person_id == person.id)
        ).all()
        kinds = {
            kind.id: kind
            for kind in db.scalars(
                select(RegisterFeeKind).where(RegisterFeeKind.id.in_({f.fee_kind_id for f in fees}))
            )
        }
        entities = entity_names(db, account_id)
        # Says nothing while the club is the only one that charges anything (#1391)
        named = entities if len(entities) > 1 else {}
        out.append(
            Section(
                "fees",
                _("Beiträge"),
                tuple(
                    row(
                        ("name", _("Beitragsart"), kinds[f.fee_kind_id].name),
                        (
                            "legal_entity",
                            _("Rechtsträger"),
                            named.get(kinds[f.fee_kind_id].books_id, ""),
                        ),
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
        out.extend(_fee_account(db, person, named))
        bank = db.get(RegisterBankAccount, person.id)
        if bank is not None:
            out.append(
                Section(
                    "bank",
                    _("Bankdaten"),
                    (
                        row(
                            ("payment_method", _("Zahlungsart"), bank.payment_method.value),
                            ("iban", _("IBAN (gekürzt)"), bank.iban_hint),
                            ("holder_name", _("Kontoinhaber"), bank.holder_name),
                            ("mandate_reference", _("Mandatsreferenz"), bank.mandate_reference),
                            ("mandate_date", _("Mandat vom"), bank.mandate_date),
                            ("bic", _("BIC"), bank.bic),
                            ("mandate_first_used", _("Erste Lastschrift"), bank.mandate_first_used),
                            ("mandate_last_used", _("Letzte Lastschrift"), bank.mandate_last_used),
                            (
                                "last_mandate_reference",
                                _("Letztes Mandat, Referenz"),
                                bank.last_mandate_reference,
                            ),
                            (
                                "last_mandate_date",
                                _("Letztes Mandat vom"),
                                bank.last_mandate_date,
                            ),
                        ),
                    ),
                )
            )
        mandates = further_mandates(db, [person.id])[person.id].values()
        if mandates:
            out.append(
                Section(
                    "mandates",
                    _("Mandate für weitere Rechtsträger"),
                    tuple(
                        row(
                            ("legal_entity", _("Rechtsträger"), entities[each.books_id]),
                            ("mandate_reference", _("Mandatsreferenz"), each.mandate_reference),
                            ("mandate_date", _("Mandat vom"), each.mandate_date),
                            ("mandate_first_used", _("Erste Lastschrift"), each.mandate_first_used),
                            ("mandate_last_used", _("Letzte Lastschrift"), each.mandate_last_used),
                            (
                                "last_mandate_reference",
                                _("Letztes Mandat, Referenz"),
                                each.last_mandate_reference,
                            ),
                            (
                                "last_mandate_date",
                                _("Letztes Mandat vom"),
                                each.last_mandate_date,
                            ),
                        )
                        for each in sorted(mandates, key=lambda each: entities[each.books_id])
                    ),
                )
            )
    return out


def _fee_account(
    db: Session, person: RegisterPerson, named: Mapping[uuid.UUID, str]
) -> tuple[Section, Section]:
    """Gathers what the person was charged and what was debited from them.

    Whoever else pays for the person or is paid for is only named as the one the fee is for; that
    somebody else pays is said without the name, and so is that a fee was waived for them, because
    the reason may be about them.

    :param db: Database session.
    :param person: The person.
    :param named: Name of the legal entities by their books, empty when there is only one.
    :return: The charges and the direct debits, the latest first.
    """
    charge, debit = RegisterFeeCharge, RegisterFeeDebit
    charges = db.scalars(
        select(charge)
        .where(or_(charge.payer_person_id == person.id, charge.person_id == person.id))
        .order_by(charge.due_on.desc(), charge.id)
    )
    debits = db.scalars(
        select(debit)
        .join(RegisterFeeRun, RegisterFeeRun.id == debit.run_id)
        .where(debit.payer_person_id == person.id)
        .order_by(RegisterFeeRun.collect_on.desc(), debit.id)
    ).all()
    runs = {
        run.id: run
        for run in db.scalars(
            select(RegisterFeeRun).where(RegisterFeeRun.id.in_({each.run_id for each in debits}))
        )
    }
    return (
        Section(
            "fee_charges",
            _("Beitragsforderungen"),
            tuple(
                row(
                    ("name", _("Beitragsart"), each.title),
                    ("legal_entity", _("Rechtsträger"), named.get(each.books_id, "")),
                    ("person", _("Für"), each.person_name),
                    ("period_from", _("Von"), each.period_from),
                    ("period_to", _("Bis"), each.period_to),
                    ("due_on", _("Fällig am"), each.due_on),
                    ("amount", _("Betrag"), each.amount),
                    ("paid_on", _("Bezahlt am"), each.paid_on),
                    ("paid_via", _("Zahlungsart"), each.paid_via.value if each.paid_via else ""),
                    ("waived_on", _("Erlassen am"), each.waived_on),
                    (
                        "waive_reason",
                        _("Grund des Erlasses"),
                        each.waive_reason if each.payer_person_id == person.id else "",
                    ),
                    (
                        "other_payer",
                        _("Zahlt jemand anderes"),
                        True if each.payer_person_id != person.id else None,
                    ),
                )
                for each in charges
            ),
        ),
        Section(
            "fee_debits",
            _("Lastschriften"),
            tuple(
                row(
                    ("collect_on", _("Eingezogen am"), runs[each.run_id].collect_on),
                    ("legal_entity", _("Rechtsträger"), named.get(runs[each.run_id].books_id, "")),
                    ("cancelled", _("Zurückgenommen am"), runs[each.run_id].cancelled_at),
                    ("amount", _("Betrag"), each.amount),
                    ("purpose", _("Verwendungszweck"), each.purpose),
                    ("holder_name", _("Kontoinhaber"), each.holder_name),
                    ("mandate_reference", _("Mandatsreferenz"), each.mandate_reference),
                    ("returned_on", _("Rücklastschrift am"), each.returned_on),
                    ("return_reason", _("Grund"), each.return_reason),
                    ("return_fee", _("Gebühr der Bank"), each.return_fee),
                )
                for each in debits
            ),
        ),
    )


def _loans(db: Session, account_id: uuid.UUID, person: RegisterPerson) -> Section:
    """Gathers what the person borrowed from the groups of the club.

    :param db: Database session.
    :param account_id: The club; only its groups are looked at.
    :param person: The person.
    :return: The loans, the latest first.
    """
    groups = {g.id: g.name for g in db.scalars(select(Group).where(Group.account_id == account_id))}
    loans = db.scalars(
        select(Loan)
        .where(loans_of(account_id, person.id, person.user_id))
        .order_by(Loan.issued_on.desc())
    ).all()
    return Section(
        "loans",
        _("Ausleihen"),
        tuple(
            row(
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


def _change_notices(db: Session, person: RegisterPerson) -> Section:
    """Lists the notes that the person changed a part of their own sheet.

    :param db: Database session.
    :param person: The person.
    :return: One entry per note, without values: the note holds none.
    """
    notices = db.scalars(
        select(RegisterChangeNotice)
        .where(RegisterChangeNotice.person_id == person.id)
        .order_by(RegisterChangeNotice.changed_at)
    ).all()
    return Section(
        "change_notices",
        _("Hinweise auf eigene Änderungen"),
        tuple(
            row(
                ("part", _("Teil"), notice.part.value),
                ("changed_at", _("Geändert am"), notice.changed_at),
                ("done_at", _("Erledigt am"), notice.done_at),
            )
            for notice in notices
        ),
    )


def _bank_log(db: Session, person: RegisterPerson) -> Section:
    """Lists when somebody looked at the bank data of the person.

    Who it was stays out: that is data about somebody else, and the club decides whether to tell.

    :param db: Database session.
    :param person: The person.
    :return: Time and action of every access.
    """
    looks = db.scalars(
        select(RegisterBankAccess)
        .where(RegisterBankAccess.person_id == person.id)
        .order_by(RegisterBankAccess.at)
    ).all()
    return Section(
        "bank_access",
        _("Zugriffe auf die Bankdaten"),
        tuple(
            row(("at", _("Zeit"), look.at), ("action", _("Vorgang"), look.action)) for look in looks
        ),
    )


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
            row(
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
        for number, entry in enumerate(section.rows, start=1):
            if len(section.rows) > 1:
                facts.append(
                    (
                        f"{number}.",
                        " · ".join(f"{label}: {_shown(text)}" for _k, label, text in entry),
                    )
                )
            else:
                facts.extend((label, _shown(text)) for _k, label, text in entry)
        out.append((section.title, tuple(facts)))
    return tuple(out)
