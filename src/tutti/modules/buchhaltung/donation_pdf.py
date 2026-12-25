# SPDX-License-Identifier: AGPL-3.0-or-later
"""Draws a donation receipt after the binding templates of the tax administration (#700).

Source: BMF of 7 November 2013 (BStBl I S. 1333), still binding by EStH 2025, annex 37 I. The
templates are annex 3 (money), annex 4 (a thing) and annex 14 (collective receipt with its list),
all for bodies after § 5 Abs. 1 Nr. 9 KStG. Rules this file follows:

- **Wording and order stay as they are.** The texts below are quotes, so they are never translated
  and never reworded. Only what applies is printed, with its box ticked. The notes on liability and
  on the age of the notice are always there.
- The receipt has **one page A4**; long texts make the type smaller. The list of a collective
  receipt is a page of its own.
- The amount stands in figures and in words. A running number is allowed, thanks or advertising
  are not.
- Without a signature by hand the receipt names the notification of the tax office, and the PDF is
  read-only (R 10b.1 Abs. 4 EStR).
"""

import secrets
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

import pymupdf

from tutti.labels.render import FONT_NAMES, PT_PER_MM, fit_text, keep_balanced, wrap_all
from tutti.models import DonationKind, DonationOrigin, DonationReceiptKind, NoticeKind
from tutti.print_design import BLACK, SheetFonts

PAGE_WIDTH, PAGE_HEIGHT = 210 * PT_PER_MM, 297 * PT_PER_MM
MARGIN_X, MARGIN_Y = 20 * PT_PER_MM, 15 * PT_PER_MM
WIDTH = PAGE_WIDTH - 2 * MARGIN_X
BOTTOM = PAGE_HEIGHT - MARGIN_Y
PAD = 6.0
# Type sizes that are tried from the top until everything stands on one page
TEXT_SIZES = (9.5, 9.0, 8.5, 8.0, 7.5, 7.0, 6.5)
LEADING = 1.3
SIGNATURE_WIDTH, SIGNATURE_HEIGHT = 55 * PT_PER_MM, 14 * PT_PER_MM

# ---- wording of the templates ----------------------------------------------------------------

ISSUER = "Aussteller (Bezeichnung und Anschrift der steuerbegünstigten Einrichtung)"
TITLES = {
    DonationReceiptKind.MONEY: "Bestätigung über Geldzuwendungen/Mitgliedsbeitrag",
    DonationReceiptKind.IN_KIND: "Bestätigung über Sachzuwendungen",
    DonationReceiptKind.COLLECTIVE: "Sammelbestätigung über Geldzuwendungen/Mitgliedsbeiträge",
}
SUBTITLE = (
    "im Sinne des § 10b des Einkommensteuergesetzes an eine der in § 5 Abs. 1 Nr. 9 des "
    "Körperschaftsteuergesetzes bezeichneten Körperschaften, Personenvereinigungen oder "
    "Vermögensmassen"
)
DONOR = "Name und Anschrift des Zuwendenden:"
# Headings of the three cells with amount and day
CELLS = {
    DonationReceiptKind.MONEY: (
        "Betrag der Zuwendung – in Ziffern\u00a0–",
        "– in Buchstaben\u00a0–",
        "Tag der Zuwendung:",
    ),
    DonationReceiptKind.IN_KIND: (
        "Wert der Zuwendung – in Ziffern\u00a0–",
        "– in Buchstaben\u00a0–",
        "Tag der Zuwendung:",
    ),
    DonationReceiptKind.COLLECTIVE: (
        "Gesamtbetrag der Zuwendung – in Ziffern\u00a0–",
        "– in Buchstaben\u00a0–",
        "Zeitraum der Sammelbestätigung:",
    ),
}
WAIVER = "Es handelt sich um den Verzicht auf Erstattung von Aufwendungen"
THING = "Genaue Bezeichnung der Sachzuwendung mit Alter, Zustand, Kaufpreis usw."
ORIGINS = {
    DonationOrigin.BUSINESS: (
        "Die Sachzuwendung stammt nach den Angaben des Zuwendenden aus dem Betriebsvermögen. Die "
        "Zuwendung wurde nach dem Wert der Entnahme (ggf. mit dem niedrigeren gemeinen Wert) und "
        "nach der Umsatzsteuer, die auf die Entnahme entfällt, bewertet."
    ),
    DonationOrigin.PRIVATE: (
        "Die Sachzuwendung stammt nach den Angaben des Zuwendenden aus dem Privatvermögen."
    ),
    DonationOrigin.UNKNOWN: (
        "Der Zuwendende hat trotz Aufforderung keine Angaben zur Herkunft der Sachzuwendung "
        "gemacht."
    ),
}
VALUATION = (
    "Geeignete Unterlagen, die zur Wertermittlung gedient haben, z. B. Rechnung, Gutachten, "
    "liegen vor."
)
EXEMPT = (
    "Wir sind wegen Förderung {purposes} nach dem Freistellungsbescheid bzw. nach der Anlage zum "
    "Körperschaftsteuerbescheid des Finanzamtes {office}, StNr. {number}, vom {day} für den "
    "letzten Veranlagungszeitraum {period} nach § 5 Abs. 1 Nr. 9 des Körperschaftsteuergesetzes "
    "von der Körperschaftsteuer und nach § 3 Nr. 6 des Gewerbesteuergesetzes von der "
    "Gewerbesteuer befreit."
)
STATUTES = (
    "Die Einhaltung der satzungsmäßigen Voraussetzungen nach den §§ 51, 59, 60 und 61 AO wurde vom "
    "Finanzamt {office}, StNr. {number}, mit Bescheid vom {day} nach § 60a AO gesondert "
    "festgestellt. Wir fördern nach unserer Satzung die Zwecke „Förderung {purposes}“."
)
USED = "Es wird bestätigt, dass die Zuwendung nur zur Förderung {purposes} verwendet wird."
FEES_HEADING = (
    "Nur für steuerbegünstigte Einrichtungen, bei denen die Mitgliedsbeiträge steuerlich nicht "
    "abziehbar sind:"
)
NO_FEE = (
    "Es wird bestätigt, dass es sich nicht um einen Mitgliedsbeitrag handelt, dessen Abzug nach "
    "§ 10b Abs. 1 des Einkommensteuergesetzes ausgeschlossen ist."
)
NO_OTHER = (
    "Es wird bestätigt, dass über die in der Gesamtsumme enthaltenen Zuwendungen keine weiteren "
    "Bestätigungen, weder formelle Zuwendungsbestätigungen noch Beitragsquittungen oder Ähnliches "
    "ausgestellt wurden und werden."
)
SEE_LIST = (
    "Ob es sich um den Verzicht auf Erstattung von Aufwendungen handelt, ist der Anlage zur "
    "Sammelbestätigung zu entnehmen."
)
SIGNATURE = "(Ort, Datum und Unterschrift des Zuwendungsempfängers)"
MACHINE = (
    "Diese Zuwendungsbestätigung wurde maschinell erstellt und ist ohne eigenhändige Unterschrift "
    "gültig. Das Verfahren wurde dem Finanzamt {office} am {day} angezeigt."
)
NOTE = "Hinweis:"
NOTES = (
    "Wer vorsätzlich oder grob fahrlässig eine unrichtige Zuwendungsbestätigung erstellt oder "
    "veranlasst, dass Zuwendungen nicht zu den in der Zuwendungsbestätigung angegebenen "
    "steuerbegünstigten Zwecken verwendet werden, haftet für die entgangene Steuer (§ 10b Abs. 4 "
    "EStG, § 9 Abs. 3 KStG, § 9 Nr. 5 GewStG).",
    "Diese Bestätigung wird nicht als Nachweis für die steuerliche Berücksichtigung der Zuwendung "
    "anerkannt, wenn das Datum des Freistellungsbescheides länger als 5 Jahre bzw. das Datum der "
    "Feststellung der Einhaltung der satzungsmäßigen Voraussetzungen nach § 60a Abs. 1 AO länger "
    "als 3 Jahre seit Ausstellung des Bescheides zurückliegt (§ 63 Abs. 5 AO).",
)
LIST_TITLE = "Anlage zur Sammelbestätigung"
LIST_HEADINGS = (
    "Datum der Zuwendung",
    "Art der Zuwendung (Geldzuwendung/Mitgliedsbeitrag)",
    "Verzicht auf die Erstattung von Aufwendungen (ja/nein)",
    "Betrag",
)
LIST_KIND = "Geldzuwendung"
LIST_TOTAL = "Gesamtsumme"


# ---- content ---------------------------------------------------------------------------------


@dataclass(frozen=True)
class Gift:
    """A donation as the receipt prints it; the last ones are only for a thing."""

    kind: DonationKind
    amount: Decimal
    donated_on: date
    description: str = ""
    age: str = ""
    condition: str = ""
    purchase_price: Decimal | None = None
    origin: DonationOrigin | None = None
    valuation: str = ""
    has_document: bool = False


@dataclass(frozen=True)
class Sheet:
    """Everything a receipt says.

    :param kind: Which template.
    :param label: Running number.
    :param replaces: Number of the cancelled receipt it takes the place of, empty for none.
    :param club: Name and address of the club, a line each.
    :param donor: Name and address of the donor, a line each.
    :param gifts: The donations; a collective receipt has several.
    :param period: First and last day of a collective receipt.
    :param purposes: Tax-privileged purposes, as they follow on "Förderung".
    :param tax_office: Name of the tax office without "Finanzamt".
    :param fees_deductible: Whether membership fees can be deducted; if not, the receipt says that
        this is none.
    :param place: City of the club, for the line of the signature.
    :param machine_reported_on: Day the tax office was told, ``None`` for a signature by hand.
    :param signature: Picture of the signature as PNG.
    :param signer: Who signed it.
    :param sample: Whether it is only a specimen.
    """

    kind: DonationReceiptKind
    label: str
    club: Sequence[str]
    donor: Sequence[str]
    gifts: Sequence[Gift]
    period: tuple[date, date]
    issued_on: date
    purposes: str
    notice_kind: NoticeKind
    notice_date: date
    notice_period: str
    tax_office: str
    tax_number: str
    fees_deductible: bool
    place: str
    replaces: str = ""
    machine_reported_on: date | None = None
    signature: bytes | None = None
    signer: str = ""
    sample: bool = False

    @property
    def amount(self) -> Decimal:
        """Adds the donations up.

        :return: The sum.
        """
        return sum((gift.amount for gift in self.gifts), Decimal(0))


def day_text(day: date) -> str:
    """Writes a day the German way, whatever the language of the user.

    :param day: The day.
    :return: ``22.12.2026``.
    """
    return f"{day:%d.%m.%Y}"


def money_text(amount: Decimal) -> str:
    """Writes an amount the German way.

    :param amount: The amount.
    :return: ``1.322,50 €``.
    """
    return f"{amount:,.2f} €".translate(str.maketrans(",.", ".,"))


UNITS = (
    *("null", "ein", "zwei", "drei", "vier", "fünf", "sechs", "sieben", "acht", "neun"),
    *("zehn", "elf", "zwölf", "dreizehn", "vierzehn", "fünfzehn", "sechzehn", "siebzehn"),
    *("achtzehn", "neunzehn"),
)
TENS = (
    *("", "", "zwanzig", "dreißig", "vierzig"),
    *("fünfzig", "sechzig", "siebzig", "achtzig", "neunzig"),
)


def _below_thousand(number: int) -> str:
    """Writes a number from 0 to 999 in words, one as "ein".

    :param number: The number.
    :return: The word, empty for zero.
    """
    hundreds, rest = divmod(number, 100)
    word = f"{UNITS[hundreds]}hundert" if hundreds else ""
    if rest >= 20:
        tens, unit = divmod(rest, 10)
        return word + (f"{UNITS[unit]}und" if unit else "") + TENS[tens]
    return word + (UNITS[rest] if rest else "")


def number_words(number: int) -> str:
    """Writes a whole number in German words, as it stands in front of a noun.

    :param number: From 0 to 999,999,999.
    :return: For 1322 ``eintausenddreihundertzweiundzwanzig``.
    """
    if number == 0:
        return UNITS[0]
    millions, rest = divmod(number, 1_000_000)
    thousands, units = divmod(rest, 1000)
    parts = []
    if millions:
        parts.append("eine Million" if millions == 1 else f"{_below_thousand(millions)} Millionen")
    small = (f"{_below_thousand(thousands)}tausend" if thousands else "") + _below_thousand(units)
    if small:
        parts.append(small)
    return " ".join(parts)


def amount_words(amount: Decimal) -> str:
    """Writes an amount in German words.

    :param amount: The amount, two decimals.
    :return: ``eintausenddreihundertzweiundzwanzig Euro und fünfzig Cent``.
    """
    euros, cents = divmod(int(amount * 100), 100)
    text = f"{number_words(euros)} Euro"
    return f"{text} und {number_words(cents)} Cent" if cents else text


# ---- drawing ---------------------------------------------------------------------------------


class _Page:
    """A page that is written from top to bottom; ``y`` is the upper edge of the next block."""

    def __init__(self, document: pymupdf.Document, fonts: SheetFonts, size: float) -> None:
        """Adds the page.

        :param document: The PDF.
        :param fonts: Its fonts.
        :param size: Size of the running text.
        """
        self.page = keep_balanced(document.new_page(width=PAGE_WIDTH, height=PAGE_HEIGHT))
        fonts.add_to(self.page)
        self.size = size
        self.y = MARGIN_Y

    def lines(
        self,
        text: str,
        *,
        x: float = MARGIN_X,
        width: float = WIDTH,
        weight: str = "regular",
        size: float | None = None,
    ) -> None:
        """Writes a text, wrapped to a width.

        :param text: The text.
        :param x: Left edge.
        :param width: Available width.
        :param weight: ``regular`` or ``bold``.
        :param size: Size of the type, the running text without one.
        """
        size = size or self.size
        for line in wrap_all(text, weight, size, width):
            self.page.insert_text(
                (x, self.y + size), line, fontname=FONT_NAMES[weight], fontsize=size, color=BLACK
            )
            self.y += size * LEADING

    def gap(self, factor: float = 0.8) -> None:
        """Leaves room.

        :param factor: In heights of the running text.
        """
        self.y += self.size * factor

    def box(self, draw: Callable[[], None]) -> None:
        """Draws a frame around what is written.

        :param draw: Writes the content.
        """
        top = self.y
        self.y += PAD * 0.7
        draw()
        self.y += PAD * 0.7
        self.page.draw_rect(
            pymupdf.Rect(MARGIN_X, top, MARGIN_X + WIDTH, self.y), color=BLACK, width=0.8
        )

    def ticked(self, text: str, *, x: float = MARGIN_X, width: float = WIDTH) -> None:
        """Writes a sentence with a ticked box in front.

        :param text: The sentence.
        :param x: Left edge of the box.
        :param width: Width of box and text.
        """
        self.tick(x, self.y + self.size * 0.15, True)
        indent = self.size * 1.7
        self.lines(text, x=x + indent, width=width - indent)

    def tick(self, x: float, y: float, on: bool) -> None:
        """Draws a box.

        :param x: Left edge.
        :param y: Upper edge.
        :param on: Whether it is ticked.
        """
        edge = self.size * 0.95
        self.page.draw_rect(pymupdf.Rect(x, y, x + edge, y + edge), color=BLACK, width=0.8)
        if on:
            inset = edge * 0.2
            for start, end in (
                ((x + inset, y + inset), (x + edge - inset, y + edge - inset)),
                ((x + edge - inset, y + inset), (x + inset, y + edge - inset)),
            ):
                self.page.draw_line(start, end, color=BLACK, width=1.1)


def _cells(page: _Page, headings: Sequence[str], values: Sequence[str]) -> None:
    """Draws the frame with the amount in figures, in words and the day.

    :param page: The page.
    :param headings: Heading of each cell.
    :param values: Value of each cell.
    """
    top, x, bottoms, edges = page.y, MARGIN_X, [], []
    widths = [WIDTH * share for share in (0.3, 0.42, 0.28)]
    for heading, value, width in zip(headings, values, widths, strict=True):
        page.y = top + PAD * 0.7
        page.lines(heading, x=x + PAD, width=width - 2 * PAD, size=page.size * 0.9)
        page.y += 1.5
        page.lines(value, x=x + PAD, width=width - 2 * PAD, weight="bold")
        bottoms.append(page.y)
        x += width
        edges.append(x)
    page.y = max(bottoms) + PAD * 0.7
    page.page.draw_rect(
        pymupdf.Rect(MARGIN_X, top, MARGIN_X + WIDTH, page.y), color=BLACK, width=0.8
    )
    for edge in edges[:-1]:
        page.page.draw_line((edge, top), (edge, page.y), color=BLACK, width=0.8)


def _thing(page: _Page, gift: Gift) -> None:
    """Writes the exact description of a thing and where it comes from.

    :param page: The page.
    :param gift: The donation.
    """
    details = [
        f"{name}: {value}"
        for name, value in (
            ("Alter", gift.age),
            ("Zustand", gift.condition),
            ("Kaufpreis", money_text(gift.purchase_price) if gift.purchase_price else ""),
            ("Wertermittlung", gift.valuation),
        )
        if value
    ]

    def content() -> None:
        """Writes the content of the frame."""
        inner = {"x": MARGIN_X + PAD, "width": WIDTH - 2 * PAD}
        page.lines(THING, size=page.size * 0.9, **inner)
        page.y += 1.5
        page.lines(gift.description, weight="bold", **inner)
        if details:
            page.lines(", ".join(details), **inner)

    page.box(content)
    page.gap()
    if gift.origin is not None:
        page.ticked(ORIGINS[gift.origin])
        page.gap(0.3)
    if gift.has_document:
        page.ticked(VALUATION)
        page.gap(0.3)
    page.gap(0.5)


def _draw_first(document: pymupdf.Document, fonts: SheetFonts, sheet: Sheet, size: float) -> float:
    """Draws the page of the receipt.

    :param document: The PDF.
    :param fonts: Its fonts.
    :param sheet: What it says.
    :param size: Size of the running text.
    :return: Lower edge of the last line, below ``BOTTOM`` when it did not fit.
    """
    page = _Page(document, fonts, size)
    inner = {"x": MARGIN_X + PAD, "width": WIDTH - 2 * PAD}

    def address(heading: str, lines: Sequence[str]) -> Callable[[], None]:
        """Prepares a frame with a name and an address.

        :param heading: Small text on top.
        :param lines: Name and address.
        :return: Writes the content of the frame.
        """

        def content() -> None:
            """Writes the content of the frame."""
            page.lines(heading, size=size * 0.9, **inner)
            page.y += 1.5
            page.lines(lines[0], weight="bold", **inner)
            for line in lines[1:]:
                page.lines(line, **inner)

        return content

    label = f"Nr. {sheet.label}" + (f" (ersetzt {sheet.replaces})" if sheet.replaces else "")
    page.lines(label, size=size * 0.9)
    page.gap(0.4)
    page.box(address(ISSUER, sheet.club))
    page.gap()
    page.lines(TITLES[sheet.kind], weight="bold", size=size * 1.3)
    page.gap(0.2)
    page.lines(SUBTITLE, size=size * 1.05)
    page.gap()
    page.box(address(DONOR, sheet.donor))
    page.gap()
    collective = sheet.kind == DonationReceiptKind.COLLECTIVE
    first = sheet.gifts[0]
    _cells(
        page,
        CELLS[sheet.kind],
        (
            money_text(sheet.amount),
            amount_words(sheet.amount),
            f"{day_text(sheet.period[0])} – {day_text(sheet.period[1])}"
            if collective
            else day_text(first.donated_on),
        ),
    )
    page.gap()
    if sheet.kind == DonationReceiptKind.MONEY:
        waived = first.kind == DonationKind.EXPENSE_WAIVER
        top = page.y
        page.lines(WAIVER)
        for x, word, on in ((0.72, "Ja", waived), (0.86, "Nein", not waived)):
            left = MARGIN_X + WIDTH * x
            page.page.insert_text(
                (left, top + size), word, fontname=FONT_NAMES["regular"], fontsize=size
            )
            page.tick(left + size * 2.8, top + size * 0.15, on)
        page.gap()
    elif sheet.kind == DonationReceiptKind.IN_KIND:
        _thing(page, first)
    wording = STATUTES if sheet.notice_kind == NoticeKind.STATUTES else EXEMPT
    page.ticked(
        wording.format(
            purposes=sheet.purposes,
            office=sheet.tax_office,
            number=sheet.tax_number,
            day=day_text(sheet.notice_date),
            period=sheet.notice_period,
        )
    )
    page.gap()

    def used() -> None:
        """Writes what the gift is used for and that it is no fee."""
        page.lines(USED.format(purposes=sheet.purposes), **inner)
        if sheet.kind != DonationReceiptKind.IN_KIND and not sheet.fees_deductible:
            page.gap(0.5)
            page.lines(FEES_HEADING, weight="bold", **inner)
            page.gap(0.2)
            page.ticked(NO_FEE, **inner)

    page.box(used)
    page.gap()
    if collective:
        page.lines(NO_OTHER)
        page.gap(0.5)
        page.lines(SEE_LIST)
        page.gap(0.5)
    _signature(page, sheet)
    page.gap()
    page.lines(NOTE, weight="bold")
    for note in NOTES:
        page.lines(note, size=size * 0.95)
        page.gap(0.4)
    return page.y


def _signature(page: _Page, sheet: Sheet) -> None:
    """Draws the line with place, day and signature.

    :param page: The page.
    :param sheet: What the receipt says.
    """
    size, top = page.size, page.y
    line_y = top + SIGNATURE_HEIGHT + size * 0.4
    page.page.insert_text(
        (MARGIN_X, line_y - size * 0.4),
        fit_text(f"{sheet.place}, {day_text(sheet.issued_on)}", "regular", size, WIDTH * 0.5),
        fontname=FONT_NAMES["regular"],
        fontsize=size,
    )
    machine = sheet.machine_reported_on is not None and sheet.signature is not None
    if machine:
        left = MARGIN_X + WIDTH * 0.55
        page.page.insert_image(
            pymupdf.Rect(left, top, left + SIGNATURE_WIDTH, line_y - 1),
            stream=sheet.signature,
            keep_proportion=True,
        )
    page.page.draw_line((MARGIN_X, line_y), (MARGIN_X + WIDTH, line_y), color=BLACK, width=0.8)
    page.y = line_y + 1.5
    page.lines(SIGNATURE, size=size * 0.9)
    if machine and sheet.machine_reported_on is not None:
        page.y -= size * 0.9 * LEADING
        page.lines(sheet.signer, x=MARGIN_X + WIDTH * 0.55, width=WIDTH * 0.45, size=size * 0.9)
        page.gap(0.3)
        page.lines(
            MACHINE.format(office=sheet.tax_office, day=day_text(sheet.machine_reported_on)),
            size=size * 0.9,
        )


def _draw_list(document: pymupdf.Document, fonts: SheetFonts, sheet: Sheet) -> None:
    """Draws the list of a collective receipt, on as many pages as it needs.

    :param document: The PDF.
    :param fonts: Its fonts.
    :param sheet: What the receipt says.
    """
    widths = [WIDTH * share for share in (0.17, 0.38, 0.29, 0.16)]
    rows = [
        (
            day_text(gift.donated_on),
            LIST_KIND,
            "ja" if gift.kind == DonationKind.EXPENSE_WAIVER else "nein",
            money_text(gift.amount),
        )
        for gift in sheet.gifts
    ]
    page: _Page | None = None

    def table_row(target: _Page, cells: Sequence[str], weight: str) -> None:
        """Draws a row of the table with its frames.

        :param target: The page.
        :param cells: Texts of the columns.
        :param weight: ``regular`` or ``bold``.
        """
        top, x, bottoms = target.y, MARGIN_X, []
        for cell, width in zip(cells, widths, strict=True):
            target.y = top + 3
            target.lines(cell, x=x + 4, width=width - 8, weight=weight)
            bottoms.append(target.y)
            x += width
        target.y, x = max(bottoms) + 3, MARGIN_X
        for width in widths:
            target.page.draw_rect(pymupdf.Rect(x, top, x + width, target.y), color=BLACK, width=0.6)
            x += width

    for row in rows:
        if page is None or page.y > BOTTOM - 60:
            page = _Page(document, fonts, 9.0)
            page.lines(LIST_TITLE, weight="bold", size=12)
            page.gap(0.3)
            page.lines(f"Nr. {sheet.label}, {sheet.donor[0]}")
            page.gap()
            table_row(page, LIST_HEADINGS, "bold")
        table_row(page, row, "regular")
    assert page is not None
    page.gap(1.2)
    page.lines(f"{LIST_TOTAL}: {money_text(sheet.amount)}", weight="bold", size=10)


def render_receipt(sheet: Sheet) -> bytes:
    """Draws a donation receipt.

    :param sheet: What it says.
    :return: The PDF; it can be read and printed, changing it needs a password nobody knows.
    """
    for size in TEXT_SIZES:
        document, fonts = pymupdf.open(), SheetFonts(None)
        if _draw_first(document, fonts, sheet, size) <= BOTTOM or size == TEXT_SIZES[-1]:
            break
        document.close()
    if sheet.kind == DonationReceiptKind.COLLECTIVE:
        _draw_list(document, fonts, sheet)
    if sheet.sample:
        for page in document:
            page.insert_text(
                (MARGIN_X + WIDTH * 0.82, MARGIN_Y + 8),
                "MUSTER",
                fontname=FONT_NAMES["bold"],
                fontsize=15,
                color=(0.75, 0.1, 0.1),
            )
    document.set_metadata({"title": f"{TITLES[sheet.kind]} {sheet.label}", "producer": "Tutti"})
    document.subset_fonts()
    data = document.tobytes(
        garbage=3,
        deflate=True,
        encryption=pymupdf.PDF_ENCRYPT_AES_256,
        owner_pw=secrets.token_urlsafe(24),
        permissions=int(
            pymupdf.PDF_PERM_PRINT | pymupdf.PDF_PERM_PRINT_HQ | pymupdf.PDF_PERM_ACCESSIBILITY
        ),
    )
    document.close()
    return data


def merge(files: Sequence[bytes]) -> bytes:
    """Puts receipts into one file for printing.

    :param files: The stored PDFs.
    :return: One PDF with all pages in this order.
    """
    merged = pymupdf.open()
    for content in files:
        with pymupdf.open(stream=content, filetype="pdf") as part:
            merged.insert_pdf(part)
    data = merged.tobytes(garbage=3, deflate=True)
    merged.close()
    return data
