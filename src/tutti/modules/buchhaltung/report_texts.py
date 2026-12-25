# SPDX-License-Identifier: AGPL-3.0-or-later
"""Sentences the pages and PDFs of the reports share (#703)."""

from tutti.i18n import _, format_money_grouped, ngettext
from tutti.models import Sphere
from tutti.modules.buchhaltung.labels import SPHERES
from tutti.modules.buchhaltung.sphere_report import CommercialLimit, LimitState


def sphere_name(sphere: Sphere | None) -> str:
    """Names a tax area.

    :param sphere: The area, ``None`` for lines without one.
    :return: Its name.
    """
    return str(SPHERES[sphere]) if sphere is not None else _("Ohne Bereich")


def drafts_text(drafts: int) -> str:
    """Says that drafts are missing in a report.

    :param drafts: How many, one or more.
    :return: A sentence.
    """
    text = ngettext(
        "%(num)s Entwurf zählt noch nicht.", "%(num)s Entwürfe zählen noch nicht.", drafts
    )
    return text % {"num": drafts}


def reversals_text(reversals: int) -> str:
    """Says that entries of other years were taken back in this one.

    :param reversals: How many, one or more.
    :return: Two sentences.
    """
    text = ngettext(
        "%(num)s Storno nimmt eine Buchung aus einem anderen Geschäftsjahr zurück und ändert die "
        "Zahlen dieses Jahres. Klär mit dem Steuerberater, in welches Jahr sie gehört.",
        "%(num)s Stornos nehmen Buchungen aus einem anderen Geschäftsjahr zurück und ändern die "
        "Zahlen dieses Jahres. Klär mit dem Steuerberater, in welches Jahr sie gehören.",
        reversals,
    )
    return text % {"num": reversals}


def limit_text(limit: CommercialLimit) -> list[str]:
    """Explains how close the commercial business is to the limit of the taxation.

    :param limit: Limit and income.
    :return: What is reached, then what it means, then a hint while the limit of the year is not
        known.
    """
    texts = [
        _(
            "Besteuerungsgrenze {year}: {income} von {limit} im wirtschaftlichen "
            "Geschäftsbetrieb ({percent} %)"
        ).format(
            year=limit.year,
            income=format_money_grouped(limit.income),
            limit=format_money_grouped(limit.limit),
            percent=limit.percent,
        ),
        {
            LimitState.OK: _(
                "Bis zu dieser Grenze zahlt der Verein für den Geschäftsbetrieb keine "
                "Körperschaft- und Gewerbesteuer (§ 64 Abs. 3 AO). Es zählen die Einnahmen "
                "einschließlich Umsatzsteuer."
            ),
            LimitState.WARNING: _(
                "Die Grenze ist nah. Wird sie überschritten, ist der ganze Geschäftsbetrieb "
                "steuerpflichtig, nicht nur der Teil darüber (§ 64 Abs. 3 AO)."
            ),
            LimitState.EXCEEDED: _(
                "Die Grenze ist überschritten. Damit ist der ganze Geschäftsbetrieb "
                "steuerpflichtig, nicht nur der Teil darüber (§ 64 Abs. 3 AO). Ob Steuer anfällt, "
                "hängt vom Gewinn ab. Sprich mit dem Steuerberater."
            ),
        }[limit.state],
    ]
    if limit.source_year != limit.year:
        texts.append(
            _(
                "Für {year} kennt Tutti die Grenze noch nicht und rechnet mit der von {source}."
            ).format(year=limit.year, source=limit.source_year)
        )
    return texts
