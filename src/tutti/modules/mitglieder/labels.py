# SPDX-License-Identifier: AGPL-3.0-or-later
"""Names of the stored keys of the card index that more than one page shows."""

from tutti.i18n import N_, _l
from tutti.models.register import (
    FieldKind,
    FieldVisibility,
    HonourBasis,
    HonourIssuer,
    StatusMeaning,
)
from tutti.models.register_fee_runs import FeeRunStatus

# What a status can mean, in the words of the page (#1066)
MEANINGS = {
    StatusMeaning.ACTIVE: N_("Aktives Mitglied"),
    StatusMeaning.SUPPORTING: N_("Förderndes oder passives Mitglied"),
    StatusMeaning.HONORARY: N_("Ehrenmitglied"),
    StatusMeaning.EXTERNAL: N_("Kein Mitglied: nur als Angehörige(r) in der Kartei"),
    StatusMeaning.HELPER: N_("Kein Mitglied: hilft aus"),
    StatusMeaning.GUEST: N_("Kein Mitglied: Gast"),
    StatusMeaning.LEFT: N_("Ausgetreten"),
    StatusMeaning.DECEASED: N_("Verstorben"),
}
FIELD_KIND_LABELS = {
    FieldKind.TEXT: _l("Text"),
    FieldKind.NUMBER: _l("Zahl"),
    FieldKind.DATE: _l("Datum"),
    FieldKind.BOOL: _l("Ja oder nein"),
    FieldKind.CHOICE: _l("Auswahl"),
}
VISIBILITY_LABELS = {
    FieldVisibility.READ: _l("Alle, die die Kartei lesen"),
    FieldVisibility.EDIT: _l("Nur wer Mitglieder bearbeiten darf"),
}
ISSUER_LABELS = {
    HonourIssuer.ASSOCIATION: _l("Verband"),
    HonourIssuer.CLUB: _l("Verein"),
    HonourIssuer.DISTRICT: _l("Kreis"),
}
BASIS_LABELS = {
    HonourBasis.ACTIVE_YEARS: _l("Aktive Jahre"),
    HonourBasis.MEMBER_YEARS: _l("Mitgliedsjahre"),
    HonourBasis.FUNCTION_YEARS: _l("Funktionsjahre"),
    HonourBasis.SUPPORTING_YEARS: _l("Fördernde Jahre"),
    HonourBasis.TOTAL_YEARS: _l("Gesamtmitgliedschaft"),
    HonourBasis.CONDITIONS: _l("Eine von mehreren Voraussetzungen"),
    HonourBasis.NONE: _l("Ohne Regel"),
}
RUN_STATUS_LABELS = {
    FeeRunStatus.DRAFT: _l("Entwurf"),
    FeeRunStatus.CLOSED: _l("abgeschlossen"),
    FeeRunStatus.CANCELLED: _l("zurückgenommen"),
}
