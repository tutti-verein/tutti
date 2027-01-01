# SPDX-License-Identifier: AGPL-3.0-or-later
"""Draws the declaration of joining with its SEPA mandate as a PDF to fill in by hand (#1429).

The first page asks for the person and is signed, the second one holds the mandate for direct
debits. The wording of the mandate is the one the SEPA rulebook asks for, so nobody can change it
in the setup; the texts around it come from ``joining_form.py``. A form without a mandate has only
the first part. The form is blank: it never carries data of a person.
"""

import uuid
from dataclasses import dataclass

from sqlalchemy.orm import Session

from tutti.config import Settings
from tutti.filestore import file_store
from tutti.groups.service import slugify
from tutti.i18n import _
from tutti.models import Group
from tutti.modules.mitglieder import fee_entities, joining_form
from tutti.modules.mitglieder.fee_entities import Entity
from tutti.modules.mitglieder.joining_form import LINK, JoiningForm
from tutti.paper_form import SMALL_SIZE, FormWriter, PaperForm, load_form


@dataclass(frozen=True)
class JoiningSheet:
    """All the drawing needs.

    :param paper: Letterhead, footer and version.
    :param texts: Texts by key with their placeholders filled.
    :param mandate: Whether the second page belongs to it.
    :param creditor: Who collects the fee.
    :param creditor_id: Creditor identifier, empty when the club has none yet.
    """

    paper: PaperForm
    texts: dict[str, str]
    mandate: bool
    creditor: str
    creditor_id: str


def load_sheet(db: Session, settings: Settings, group: Group, form: JoiningForm) -> JoiningSheet:
    """Gathers what the form of a legal entity shows.

    :param db: Database session.
    :param settings: Settings of the app, for the file store.
    :param group: The group that prints it, its print design is used.
    :param form: The form.
    :return: The sheet ready to draw.
    """
    account_id: uuid.UUID = group.account_id
    entity: Entity = form.entity
    values = {
        "verein": entity.name,
        "beitrag": joining_form.fee_lines(db, account_id, entity),
    }
    texts = {key: joining_form.fill(text, values) for key, text in form.texts.items()}
    creditor = fee_entities.creditor_of(db, account_id, entity.id)
    return JoiningSheet(
        paper=load_form(
            group,
            file_store(settings),
            _("Beitrittserklärung"),
            entity.name,
            texts["footer"],
            texts["as_of"],
        ),
        texts=texts,
        mandate=form.mandate,
        creditor=fee_entities.creditor_name(db, account_id, entity.id),
        creditor_id=creditor.creditor_id if creditor is not None else "",
    )


def render_joining_form(sheet: JoiningSheet) -> bytes:
    """Draws the form.

    :param sheet: What ``load_sheet`` returned.
    :return: The PDF file.
    """
    writer = FormWriter(sheet.paper)
    texts = sheet.texts
    writer.space(4)
    writer.paragraph(texts["intro"])
    writer.space(2)
    writer.choices(_("Anrede"), (_("Frau"), _("Herr"), _("keine Angabe")))
    for label in (
        _("Vorname und Name"),
        _("Geburtsdatum"),
        _("Straße und Hausnummer"),
        _("PLZ und Ort"),
        _("Telefon"),
        _("E-Mail"),
    ):
        writer.blank(label)
    writer.signatures(
        (
            _("Ort, Datum"),
            _("Unterschrift (bei Minderjährigen: Erziehungsberechtigte)"),
        )
    )
    if texts["note"]:
        writer.space(3)
        writer.paragraph(texts["note"], SMALL_SIZE)
    if texts["privacy"] or texts[LINK]:
        writer.section(_("Datenschutz"), writer.code_height(texts["privacy"], texts[LINK]))
        writer.space(1)
        writer.beside_code(texts["privacy"], texts[LINK])
    if sheet.mandate:
        _draw_mandate(writer, sheet)
    return writer.finish()


def _draw_mandate(writer: FormWriter, sheet: JoiningSheet) -> None:
    """Draws the SEPA mandate on a page of its own.

    :param writer: Position in the document.
    :param sheet: What ``load_sheet`` returned.
    """
    writer.turn()
    writer.section(_("SEPA-Lastschriftmandat (wiederkehrende Zahlungen)"))
    writer.space(2)
    writer.paragraph(_("Zahlungsempfänger"), SMALL_SIZE)
    writer.paragraph(sheet.creditor, weight="bold")
    if sheet.texts["address"]:
        writer.paragraph(sheet.texts["address"])
    else:
        # A mandate names where the payee is; the club writes it down before copying the form
        writer.blank(_("Anschrift"))
        writer.space(2)
    writer.paragraph(
        _("Gläubiger-Identifikationsnummer: {number}").format(
            number=sheet.creditor_id or _("wird gesondert mitgeteilt")
        )
    )
    if sheet.texts["fee"]:
        writer.space(3)
        writer.paragraph(_("Beitrag"), SMALL_SIZE)
        writer.paragraph(sheet.texts["fee"])
    writer.space(3)
    writer.paragraph(
        _(
            "Ich ermächtige den Zahlungsempfänger {name}, Zahlungen von meinem Konto mittels "
            "Lastschrift einzuziehen. Zugleich weise ich mein Kreditinstitut an, die vom "
            "Zahlungsempfänger {name} auf mein Konto gezogenen Lastschriften einzulösen."
        ).format(name=sheet.creditor)
    )
    writer.space(2)
    writer.paragraph(
        _(
            "Hinweis: Ich kann innerhalb von acht Wochen, beginnend mit dem Belastungsdatum, die "
            "Erstattung des belasteten Betrages verlangen. Es gelten dabei die mit meinem "
            "Kreditinstitut vereinbarten Bedingungen."
        )
    )
    writer.space(2)
    for label in (
        _("Mitglied, falls abweichend"),
        _("Kontoinhaber"),
        _("Straße und Hausnummer"),
        _("PLZ und Ort"),
        _("IBAN"),
        _("Kreditinstitut"),
    ):
        writer.blank(label)
    writer.signatures((_("Ort, Datum"), _("Unterschrift Kontoinhaber")))
    if sheet.texts["mandate_note"]:
        writer.space(5)
        writer.paragraph(sheet.texts["mandate_note"], SMALL_SIZE)


def file_name(entity: Entity) -> str:
    """Names the file of a form.

    :param entity: The legal entity.
    :return: For example ``beitrittserklaerung-stadtkapelle.pdf``.
    """
    return f"beitrittserklaerung-{slugify(entity.name)}.pdf"
