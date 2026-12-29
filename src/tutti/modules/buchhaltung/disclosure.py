# SPDX-License-Identifier: AGPL-3.0-or-later
"""What the books hold about a person, for the information file of the card index (#1067).

Donors linked to the person or to their login, their donations and the receipts issued for them.
Needs ``buchhaltung.lesen`` in
the group that leads the books. The expense claims of a login are only counted: the member sees them
in full, with the documents, on their own page.
"""

from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session

from tutti.disclosure import Missing, Part, Section, Subject, not_allowed, row
from tutti.i18n import _
from tutti.models import (
    AccountingDonation,
    AccountingDonationReceipt,
    AccountingDonor,
    AccountingExpenseClaim,
)
from tutti.modules.buchhaltung.access import MODULE_KEY, READ
from tutti.modules.buchhaltung.books import books_of, legal_name
from tutti.modules.buchhaltung.start import books_set_up


def disclosure(db: Session, subject: Subject) -> Part:
    """Gathers the donor, the donations and the receipts of a person.

    :param db: Database session.
    :param subject: The person.
    :return: The part of the bookkeeping.
    """
    # Imported here: ``leading`` needs the finished list of modules, which this one is part of
    from tutti.modules.leading import leading_group

    what = _("Buchhaltung: Spenden, Zuwendungsbestätigungen und Auslagen")
    lead = leading_group(db, subject.group, MODULE_KEY)
    if lead is not None and lead.id != subject.group.id:
        # A right held in another group does not open the books
        why = _("Die Buchhaltung läuft in einer anderen Gruppe. Bitte die Auskunft dort abrufen.")
        return Part(missing=(Missing(what, why), *_other_books(db, subject)))
    if not subject.can(READ):
        return Part(missing=(Missing(what, not_allowed()), *_other_books(db, subject)))
    who = [AccountingDonor.person_id == subject.person_id]
    if subject.user_id is not None:
        # A donor linked to a person belongs to that person, whoever has the login by now
        who.append(
            and_(AccountingDonor.person_id.is_(None), AccountingDonor.user_id == subject.user_id)
        )
    donors = db.scalars(
        select(AccountingDonor)
        .where(AccountingDonor.books_id == subject.group.books_id, or_(*who))
        .order_by(AccountingDonor.created_at)
    ).all()
    ids = [donor.id for donor in donors]
    donations = db.scalars(
        select(AccountingDonation)
        .where(AccountingDonation.donor_id.in_(ids))
        .order_by(AccountingDonation.donated_on)
    ).all()
    receipts = db.scalars(
        select(AccountingDonationReceipt)
        .where(AccountingDonationReceipt.donor_id.in_(ids))
        .order_by(AccountingDonationReceipt.issued_on, AccountingDonationReceipt.number)
    ).all()
    sections = (
        Section(
            "donor",
            _("Spender"),
            tuple(
                row(
                    ("name", _("Name"), donor.name),
                    ("street", _("Straße"), donor.street),
                    ("postal_code", _("PLZ"), donor.postal_code),
                    ("city", _("Ort"), donor.city),
                    ("country", _("Land"), donor.country),
                    ("email", _("E-Mail"), donor.email),
                )
                for donor in donors
            ),
        ),
        Section(
            "donations",
            _("Spenden"),
            tuple(
                row(
                    ("donated_on", _("Datum"), donation.donated_on),
                    ("kind", _("Art"), donation.kind.value),
                    ("amount", _("Betrag"), donation.amount),
                    ("purpose", _("Zweck"), donation.purpose),
                    ("description", _("Gegenstand"), donation.description),
                )
                for donation in donations
            ),
        ),
        Section(
            "donation_receipts",
            _("Zuwendungsbestätigungen"),
            tuple(
                row(
                    ("number", _("Nummer"), receipt.label),
                    ("issued_on", _("Ausgestellt am"), receipt.issued_on),
                    ("amount", _("Betrag"), receipt.amount),
                    ("name", _("Name"), receipt.donor_name),
                    ("street", _("Straße"), receipt.donor_street),
                    ("postal_code", _("PLZ"), receipt.donor_postal_code),
                    ("city", _("Ort"), receipt.donor_city),
                    ("mail_to", _("E-Mail an"), receipt.mail_to),
                    ("cancelled_at", _("Storniert am"), receipt.cancelled_at),
                    ("cancel_reason", _("Grund der Stornierung"), receipt.cancel_reason),
                )
                for receipt in receipts
            ),
        ),
    )
    return Part(sections, (*_claims(db, subject), *_other_books(db, subject)))


def _other_books(db: Session, subject: Subject) -> tuple[Missing, ...]:
    """Names the further legal entities of the account that keep books of their own (#1389).

    Whether the person occurs there is only for those to see who may read these books.

    :param db: Database session.
    :param subject: The person.
    :return: One entry per set of books that somebody has begun to keep.
    """
    return tuple(
        Missing(
            _("Buchhaltung von „%(name)s“") % {"name": legal_name(db, books.id)},
            _("Sie wird getrennt geführt. Bitte die Auskunft dort abrufen."),
        )
        for books in books_of(db, subject.group.account_id)
        if books.id != subject.group.books_id and books_set_up(db, books.id)
    )


def _claims(db: Session, subject: Subject) -> tuple[Missing, ...]:
    """Tells that the login has expense claims, which are not repeated here.

    :param db: Database session.
    :param subject: The person.
    :return: One entry when there are some.
    """
    if subject.user_id is None:
        return ()
    count = db.scalar(
        select(func.count())
        .select_from(AccountingExpenseClaim)
        .where(
            AccountingExpenseClaim.books_id == subject.group.books_id,
            AccountingExpenseClaim.user_id == subject.user_id,
        )
    )
    if not count:
        return ()
    return (
        Missing(
            _("Auslagen: %(count)s") % {"count": count},
            _("Das Mitglied sieht sie mit Belegen unter „Meine Auslagen“."),
        ),
    )
