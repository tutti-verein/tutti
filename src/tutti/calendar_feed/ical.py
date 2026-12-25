# SPDX-License-Identifier: AGPL-3.0-or-later
"""Writes a calendar in the iCalendar format (RFC 5545) without a library (#604).

Tutti needs only a small part of the format: one ``VCALENDAR`` with ``VEVENT``s. A library would
be one more dependency to check for licence and platforms, so the few rules live here: text
values are escaped (backslash, semicolon, comma, line breaks), lines end with CRLF and are folded
after 75 octets without splitting a UTF-8 character. Timed events are written in UTC (``Z``), so
the feed needs no ``VTIMEZONE``; the calendar shows them in the zone of the device. Tasks and
event days are all-day events (``VALUE=DATE``, end exclusive), never ``VTODO``, because Google
Calendar shows no tasks of a subscribed calendar.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta

# Longest line in octets before folding, without the CRLF (RFC 5545, 3.1)
LINE_OCTETS = 75
CRLF = "\r\n"
PRODUCT_ID = "-//Tutti//Kalender-Abo//DE"


@dataclass(frozen=True)
class IcalEvent:
    """One ``VEVENT`` ready to be written.

    :param uid: Globally unique key of the event, the same on every fetch.
    :param summary: Title.
    :param day: First day.
    :param last_day: Last day of an all-day event (inclusive), ``None`` for one day.
    :param starts: Start of a timed event, aware; ``None`` for all-day.
    :param ends: End of a timed event, aware.
    :param location: Place, ``None`` for none.
    :param url: Address of the page in Tutti, ``None`` for none.
    :param categories: Name of the group, so a calendar can colour or filter by it.
    :param changed: Last change, written as ``LAST-MODIFIED``.
    """

    uid: str
    summary: str
    day: date
    last_day: date | None = None
    starts: datetime | None = None
    ends: datetime | None = None
    location: str | None = None
    url: str | None = None
    categories: str | None = None
    changed: datetime | None = None


def escape_text(value: str) -> str:
    """Escapes a TEXT value (RFC 5545, 3.3.11).

    :param value: Plain text, may hold line breaks.
    :return: The text with ``\\``, ``;``, ``,`` and line breaks escaped; carriage returns and
        other control characters are dropped.
    """
    value = value.replace("\r\n", "\n").replace("\r", "\n")
    value = "".join(ch for ch in value if ch == "\n" or ch == "\t" or ord(ch) >= 32)
    return value.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")


def fold(line: str) -> str:
    """Folds a content line after 75 octets (RFC 5545, 3.1).

    The break never falls inside a UTF-8 sequence; each continuation starts with one space,
    which counts towards its 75 octets.

    :param line: One content line without CRLF.
    :return: The line, folded with CRLF and a space where needed.
    """
    parts: list[str] = []
    current = ""
    size = 0
    limit = LINE_OCTETS
    for ch in line:
        width = len(ch.encode("utf-8"))
        if size + width > limit:
            parts.append(current)
            current = " "
            size = 1
        current += ch
        size += width
    parts.append(current)
    return CRLF.join(parts)


def _utc(value: datetime) -> str:
    """Writes a moment in UTC as ``YYYYMMDDTHHMMSSZ``.

    :param value: Aware timestamp.
    :return: The value of the property.
    """
    return value.astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")


def _day(value: date) -> str:
    """Writes a day as ``YYYYMMDD``.

    :param value: The day.
    :return: The value of the property.
    """
    return value.strftime("%Y%m%d")


def event_lines(event: IcalEvent, stamp: datetime) -> list[str]:
    """Builds the unfolded lines of one event.

    :param event: The event.
    :param stamp: ``DTSTAMP`` for an event without a known change.
    :return: Lines from ``BEGIN:VEVENT`` to ``END:VEVENT``.
    """
    # A stable stamp keeps the text the same between fetches, so the ETag holds
    stamp = event.changed or stamp
    lines = ["BEGIN:VEVENT", f"UID:{escape_text(event.uid)}", f"DTSTAMP:{_utc(stamp)}"]
    if event.starts is not None:
        ends = event.ends or event.starts + timedelta(hours=1)
        lines += [f"DTSTART:{_utc(event.starts)}", f"DTEND:{_utc(ends)}"]
    else:
        last = event.last_day or event.day
        lines += [
            f"DTSTART;VALUE=DATE:{_day(event.day)}",
            # The end of an all-day event is the day after (exclusive)
            f"DTEND;VALUE=DATE:{_day(last + timedelta(days=1))}",
            "TRANSP:TRANSPARENT",
        ]
    lines.append(f"SUMMARY:{escape_text(event.summary)}")
    if event.location:
        lines.append(f"LOCATION:{escape_text(event.location)}")
    if event.categories:
        lines.append(f"CATEGORIES:{escape_text(event.categories)}")
    if event.url:
        # URI value, not TEXT: written as it is
        lines.append(f"URL:{event.url}")
    if event.changed is not None:
        lines.append(f"LAST-MODIFIED:{_utc(event.changed)}")
    lines.append("END:VEVENT")
    return lines


def calendar_text(
    name: str, events: Iterable[IcalEvent], stamp: datetime, refresh_minutes: int = 60
) -> str:
    """Writes a whole calendar.

    :param name: Name the calendar app shows for the subscription (``X-WR-CALNAME``).
    :param events: The events in the order to write them.
    :param stamp: ``DTSTAMP`` of events without a known change, aware.
    :param refresh_minutes: Interval the feed suggests to the calendar
        (``REFRESH-INTERVAL`` and ``X-PUBLISHED-TTL``); calendars may ignore it.
    :return: The calendar with CRLF line ends, folded.
    """
    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        f"PRODID:{PRODUCT_ID}",
        "CALSCALE:GREGORIAN",
        "METHOD:PUBLISH",
        f"X-WR-CALNAME:{escape_text(name)}",
        f"REFRESH-INTERVAL;VALUE=DURATION:PT{refresh_minutes}M",
        f"X-PUBLISHED-TTL:PT{refresh_minutes}M",
    ]
    for event in events:
        lines += event_lines(event, stamp)
    lines.append("END:VCALENDAR")
    return CRLF.join(fold(line) for line in lines) + CRLF
