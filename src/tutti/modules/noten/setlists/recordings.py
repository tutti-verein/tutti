# SPDX-License-Identifier: AGPL-3.0-or-later
"""Own recordings of a setlist, e.g. the concert video on a video platform (#778).

A setlist keeps a short list of web addresses with an optional label ("Teil 1", "Playlist"). The
list is edited as a whole, in the web form, the API and the MCP tools, and it stays editable after
the setlist was played: it is no part of the played snapshot. The addresses go through the same
check as the links of a score set (``tutti.web_links``), since they end up as ``href``.
"""

from collections.abc import Iterable
from typing import Any

from tutti.i18n import N_, _
from tutti.models import Setlist, SetlistKind
from tutti.web_links import InvalidUrlError, clean_url, safe_url

# A concert has a video, maybe in parts or with a playlist; more is a link collection
MAX_RECORDINGS = 10
MAX_LABEL_LENGTH = 100

URL_MISSING = N_("Zu einer Aufnahme gehört eine Webadresse.")
LABEL_TOO_LONG = N_("Die Bezeichnung darf höchstens {max} Zeichen lang sein.")
TOO_MANY = N_("Es sind höchstens {max} Aufnahmen möglich.")
NOT_FOR_FOLDERS = N_("Aufnahmen gibt es nur für Auftritte, nicht für Mappen.")


class RecordingError(ValueError):
    """A recording is incomplete or invalid; the message can be shown to the user.

    :param message: Text for the user, translated.
    :param field: Name of the form field the message belongs to (``label`` or ``url``), if any.
    :param line: Position of the faulty line among the submitted ones, counted from 0, so the form
        can mark that line (the fields repeat); ``None`` when the message is about the whole list.
    """

    def __init__(self, message: str, field: str | None = None, line: int | None = None) -> None:
        super().__init__(message)
        self.field = field
        self.line = line

    @property
    def form_field(self) -> str | None:
        """Names the faulty field for ``flash``: ``url#2`` is the third ``url`` field of the form.

        :return: The field, with the line when known; ``None`` without a field.
        """
        if self.field is not None and self.line is not None:
            return f"{self.field}#{self.line}"
        return self.field


def clean_recordings(items: Iterable[tuple[str | None, str | None]]) -> list[dict[str, Any]]:
    """Checks the lines of a recordings list and returns them in their stored form.

    :param items: Pairs of label and address as entered, in display order. A line with neither is
        dropped (an empty row of the form).
    :return: ``{"label": str | None, "url": str}`` per line.
    :raises RecordingError: When a line has a label but no address, an address is no http or https
        address, a label is too long or there are more than ``MAX_RECORDINGS`` lines.
    """
    cleaned: list[dict[str, Any]] = []
    for line, (raw_label, raw_url) in enumerate(items):
        label = (raw_label or "").strip() or None
        try:
            url = clean_url(raw_url)
        except InvalidUrlError as error:
            raise RecordingError(str(error), "url", line) from error
        if label is None and url is None:
            continue
        if url is None:
            raise RecordingError(_(URL_MISSING), "url", line)
        if label is not None and len(label) > MAX_LABEL_LENGTH:
            raise RecordingError(_(LABEL_TOO_LONG).format(max=MAX_LABEL_LENGTH), "label", line)
        cleaned.append({"label": label, "url": url})
    if len(cleaned) > MAX_RECORDINGS:
        raise RecordingError(_(TOO_MANY).format(max=MAX_RECORDINGS))
    return cleaned


def set_recordings(setlist: Setlist, items: Iterable[tuple[str | None, str | None]]) -> None:
    """Replaces the recordings of a setlist, in any state, without committing.

    The column is assigned a new list, so the change is seen (and counts for the offline sync).

    :param setlist: The setlist, planned or played.
    :param items: Pairs of label and address, see ``clean_recordings``.
    :raises RecordingError: As ``clean_recordings``, and when a repertoire folder is given any
        recording (a folder is no event, so it has none); the setlist is not changed then.
    """
    cleaned = clean_recordings(items)
    if cleaned and setlist.kind == SetlistKind.REPERTOIRE:
        raise RecordingError(_(NOT_FOR_FOLDERS))
    setlist.recordings = cleaned


def pair_form_values(labels: list[str] | None, urls: list[str] | None) -> list[tuple[str, str]]:
    """Pairs the repeated label and address fields of the form.

    :param labels: Values of the field ``label``, one per line.
    :param urls: Values of the field ``url``, one per line.
    :return: Pairs in form order; a missing value counts as empty, so a field that is sent
        shorter than the other never shifts the lines.
    """
    labels = labels or []
    urls = urls or []
    size = max(len(labels), len(urls))
    return [
        (labels[index] if index < len(labels) else "", urls[index] if index < len(urls) else "")
        for index in range(size)
    ]


def safe_recordings(raw: object) -> list[dict[str, Any]]:
    """Reads recordings from imported data, dropping what does not pass the checks.

    For data that did not come through a form or the API (an account import): one broken line is
    dropped instead of failing the import or the page.

    :param raw: The value as read, of any type; exports from before #778 have none.
    :return: The valid lines, at most ``MAX_RECORDINGS``.
    """
    if not isinstance(raw, list):
        return []
    lines: list[dict[str, Any]] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        url = safe_url(item.get("url"))
        label = item.get("label")
        if url is None or (label is not None and not isinstance(label, str)):
            continue
        label = (label or "").strip()[:MAX_LABEL_LENGTH] or None
        lines.append({"label": label, "url": url})
    return lines[:MAX_RECORDINGS]
