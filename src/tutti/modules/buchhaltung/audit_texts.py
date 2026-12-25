# SPDX-License-Identifier: AGPL-3.0-or-later
"""Sentences the page and the report of an audit share (#704).

``check_lines`` says what the books of the period look like, one line per topic with how serious it
is; the page adds a link to the entries behind a line, the report prints the lines.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum

from tutti.i18n import _, _l, format_day, format_moment, format_money_grouped, ngettext, pgettext
from tutti.models import (
    AccountingAudit,
    AccountingAuditSample,
    AuditAdvice,
    AuditMarkState,
    AuditSampleKind,
)
from tutti.modules.buchhaltung.audit_view import AuditShow, PeriodCheck

# Numbers a line names; the rest is only counted
MAX_NAMED = 20

MARK_STATES = {
    AuditMarkState.OPEN: _l("noch zu prüfen"),
    AuditMarkState.CHECKED: _l("geprüft"),
    AuditMarkState.QUESTION: _l("Rückfrage offen"),
    AuditMarkState.ANSWERED: _l("beantwortet"),
    AuditMarkState.FINDING: _l("beanstandet"),
}
# What a note says, in the course on the page and in the report
NOTE_KINDS = {
    AuditMarkState.OPEN: _l("Zurückgesetzt"),
    AuditMarkState.CHECKED: _l("Geprüft"),
    AuditMarkState.QUESTION: _l("Rückfrage"),
    AuditMarkState.ANSWERED: _l("Antwort"),
    AuditMarkState.FINDING: _l("Beanstandung"),
}
SHOWN = {
    AuditShow.ALL: _l("Alle"),
    AuditShow.SAMPLE: _l("Stichprobe"),
    AuditShow.TO_CHECK: _l("Noch zu prüfen"),
    AuditShow.QUESTIONS: _l("Mit Rückfrage"),
    AuditShow.FINDINGS: _l("Beanstandet"),
    AuditShow.WITHOUT_DOCUMENT: _l("Ohne Beleg"),
    AuditShow.REVERSALS: _l("Stornos"),
    AuditShow.CHANGED: _l("Nach dem Buchen geändert"),
}
ADVICE = {
    AuditAdvice.DISCHARGE: _l("Entlastung empfehlen"),
    AuditAdvice.NO_DISCHARGE: _l("Entlastung nicht empfehlen"),
}


class Tone(StrEnum):
    """How serious a line is."""

    OK = "ok"
    INFO = "info"
    WARN = "warn"
    DANGER = "danger"


@dataclass(frozen=True)
class CheckLine:
    """What one check of the period found.

    :param tone: How serious it is.
    :param title: What was checked.
    :param text: What came out.
    :param show: Filter for the entries behind it, ``None`` without any.
    :param page: Page of the books about it, starting with a slash, empty without one.
    """

    tone: Tone
    title: str
    text: str
    show: AuditShow | None = None
    page: str = ""


def numbers_text(year: str, numbers: Sequence[int]) -> str:
    """Lists numbers of entries.

    :param year: Name of the fiscal year.
    :param numbers: Running numbers.
    :return: For example ``2026-0017, 2026-0018``, with "…" when there are more.
    """
    named = ", ".join(f"{year}-{number:04d}" for number in numbers[:MAX_NAMED])
    return f"{named} …" if len(numbers) > MAX_NAMED else named


def _numbers_line(row: AccountingAudit, check: PeriodCheck) -> CheckLine:
    """Tells whether a number is missing.

    :param row: The audit.
    :param check: The figures.
    :return: The line.
    """
    title, year = _("Belegnummern"), row.fiscal_year.name
    if check.missing:
        text = ngettext(
            "Es fehlt %(num)s Nummer: %(numbers)s",
            "Es fehlen %(num)s Nummern: %(numbers)s",
            len(check.missing),
        ) % {"num": len(check.missing), "numbers": numbers_text(year, check.missing)}
        return CheckLine(Tone.DANGER, title, text)
    text = _("Lückenlos bis {last}, keine Nummer fehlt.").format(
        last=numbers_text(year, [check.last_number])
    )
    return CheckLine(Tone.OK, title, text, AuditShow.ALL)


def _document_lines(check: PeriodCheck) -> list[CheckLine]:
    """Tells which entries have no receipt and whether files are damaged.

    :param check: The figures.
    :return: One or two lines.
    """
    if check.without_document:
        text = ngettext(
            "%(num)s Buchung hat keinen Beleg, die Begründung steht dabei.",
            "%(num)s Buchungen haben keinen Beleg, die Begründung steht jeweils dabei.",
            check.without_document,
        ) % {"num": check.without_document}
        lines = [CheckLine(Tone.WARN, _("Belege"), text, AuditShow.WITHOUT_DOCUMENT)]
    else:
        lines = [CheckLine(Tone.OK, _("Belege"), _("Jede Buchung hat einen Beleg."))]
    if check.lock.damaged:
        text = ngettext(
            "Die Datei von %(num)s Beleg fehlt oder wurde verändert.",
            "Die Dateien von %(num)s Belegen fehlen oder wurden verändert.",
            check.lock.damaged,
        ) % {"num": check.lock.damaged}
        lines.append(CheckLine(Tone.DANGER, _("Belegdateien"), text, page="/documents?damaged=1"))
    return lines


def _change_lines(check: PeriodCheck) -> list[CheckLine]:
    """Tells what was taken back or changed.

    :param check: The figures.
    :return: Two lines.
    """
    reversals = (
        ngettext("%(num)s Storno", "%(num)s Stornos", check.reversals) % {"num": check.reversals}
        if check.reversals
        else _("Keine.")
    )
    changed = (
        ngettext(
            "%(num)s Buchung wurde nach dem Buchen geändert. Was, steht in ihrem Verlauf.",
            "%(num)s Buchungen wurden nach dem Buchen geändert. Was, steht in ihrem Verlauf.",
            check.changed,
        )
        % {"num": check.changed}
        if check.changed
        else _("Keine.")
    )
    return [
        CheckLine(
            Tone.INFO if check.reversals else Tone.OK,
            _("Stornos"),
            reversals,
            AuditShow.REVERSALS if check.reversals else None,
        ),
        CheckLine(
            Tone.INFO if check.changed else Tone.OK,
            _("Änderungen nach dem Buchen"),
            changed,
            AuditShow.CHANGED if check.changed else None,
        ),
    ]


def _open_lines(row: AccountingAudit, check: PeriodCheck) -> list[CheckLine]:
    """Tells what of the period is not finished.

    :param row: The audit.
    :param check: The figures.
    :return: Whether the period is locked, then drafts, proposals and moved entries when there are
        any.
    """
    day = check.lock.locked_until
    if check.locked:
        lines = [
            CheckLine(
                Tone.OK,
                _("Festschreibung"),
                _("Der ganze Zeitraum ist festgeschrieben, niemand kann ihn noch ändern."),
            )
        ]
    else:
        text = (
            _("Nur bis {day} festgeschrieben. Danach lassen sich Buchungen noch ändern.").format(
                day=format_day(day)
            )
            if day is not None and day >= row.starts_on
            else _("Der Zeitraum ist nicht festgeschrieben, Buchungen lassen sich noch ändern.")
        )
        lines = [CheckLine(Tone.WARN, _("Festschreibung"), text, page="/locking")]
    period = f"starts_on={row.starts_on.isoformat()}&ends_on={row.ends_on.isoformat()}"
    if check.drafts:
        text = ngettext(
            "%(num)s Entwurf ist noch nicht gebucht.",
            "%(num)s Entwürfe sind noch nicht gebucht.",
            check.drafts,
        ) % {"num": check.drafts}
        page = f"/entries?status=draft&year=all&{period}"
        lines.append(CheckLine(Tone.WARN, _("Entwürfe"), text, page=page))
    if check.proposals:
        text = ngettext(
            "%(num)s Einkauf aus einem anderen Bereich ist noch nicht gebucht.",
            "%(num)s Einkäufe aus anderen Bereichen sind noch nicht gebucht.",
            check.proposals,
        ) % {"num": check.proposals}
        lines.append(CheckLine(Tone.WARN, _("Offene Vorschläge"), text, page="/proposals"))
    if check.moved:
        text = ngettext(
            "%(num)s gezogene Buchung liegt nach einer Änderung nicht mehr im Zeitraum: "
            "%(numbers)s",
            "%(num)s gezogene Buchungen liegen nach einer Änderung nicht mehr im Zeitraum: "
            "%(numbers)s",
            len(check.moved),
        ) % {
            "num": len(check.moved),
            "numbers": numbers_text(row.fiscal_year.name, check.moved),
        }
        lines.append(CheckLine(Tone.WARN, _("Verschobene Buchungen"), text))
    return lines


def _chain_line(check: PeriodCheck) -> CheckLine:
    """Tells whether log and locked entries are what was locked.

    :param check: The figures.
    :return: The line.
    """
    title, state, page = pgettext("accounting", "Protokoll"), check.lock, "/locking"
    if not state.checked_at:
        return CheckLine(
            Tone.WARN, title, _("Tutti hat das Protokoll noch nicht geprüft."), page=page
        )
    findings, texts = state.findings or {}, []
    if findings.get("chain") is not None:
        texts.append(
            _("Protokoll: Zeile %(number)s passt nicht zur Zeile davor.")
            % {"number": findings["chain"]}
        )
    if findings.get("count"):
        texts.append(
            ngettext(
                "%(num)s Buchung wurde verändert oder fehlt:",
                "%(num)s Buchungen wurden verändert oder fehlen:",
                findings["count"],
            )
            % {"num": findings["count"]}
            + " "
            + ", ".join(findings["entries"])
        )
    if texts:
        return CheckLine(Tone.DANGER, title, " ".join(texts), page=page)
    text = _("Protokoll und festgeschriebene Buchungen sind unverändert, geprüft am {moment}.")
    return CheckLine(Tone.OK, title, text.format(moment=format_moment(state.checked_at)), page=page)


def check_lines(row: AccountingAudit, check: PeriodCheck) -> list[CheckLine]:
    """Says what the checks of the period found.

    :param row: The audit.
    :param check: The figures.
    :return: One line per topic.
    """
    return [
        _numbers_line(row, check),
        *_document_lines(check),
        *_change_lines(check),
        *_open_lines(row, check),
        _chain_line(check),
    ]


def sample_text(sample: AccountingAuditSample) -> str:
    """Says how a sample was drawn.

    :param sample: The sample.
    :return: A sentence; a random one names its seed, so the draw can be repeated.
    """
    if sample.kind == AuditSampleKind.AMOUNT:
        text = ngettext(
            "%(num)s Buchung ab %(amount)s, von %(all)s Buchungen",
            "Alle %(num)s Buchungen ab %(amount)s, von %(all)s Buchungen",
            sample.drawn,
        )
        amount = format_money_grouped(sample.min_amount) if sample.min_amount is not None else ""
        return text % {"num": sample.drawn, "amount": amount, "all": sample.population}
    text = ngettext(
        "%(num)s von %(all)s Buchungen zufällig gezogen (Startwert %(seed)s)",
        "%(num)s von %(all)s Buchungen zufällig gezogen (Startwert %(seed)s)",
        sample.drawn,
    )
    return text % {"num": sample.drawn, "all": sample.population, "seed": sample.seed}


def advice_text(advice: AuditAdvice) -> str:
    """Writes the recommendation to the assembly.

    :param advice: The recommendation.
    :return: The sentence of the report.
    """
    if advice == AuditAdvice.DISCHARGE:
        return _("Die Kassenprüfer empfehlen der Mitgliederversammlung, den Vorstand zu entlasten.")
    return _(
        "Die Kassenprüfer empfehlen der Mitgliederversammlung, den Vorstand nicht zu entlasten."
    )
