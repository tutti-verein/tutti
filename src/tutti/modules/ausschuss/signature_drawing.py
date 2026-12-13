# SPDX-License-Identifier: AGPL-3.0-or-later
"""The drawing of a signature as an SVG path, and the check that keeps everything else out (#756).

A client sends the drawn signature as path data (the ``d`` of an SVG ``<path>``). It is stored,
drawn into the PDF and put into an SVG on the verification page, so it has to be data and nothing
else: this module accepts the commands ``M L C Q Z`` (absolute, upper case) with plain decimal
numbers and writes them back in one fixed form. Markup, attributes, entities, references, scripts,
exponents and other commands never get through. Kept apart from ``signing`` so the account
transfer can use it without importing the services of the meetings.
"""

import re

from tutti.i18n import _
from tutti.modules.ausschuss.common import CommitteeError

# Longest drawing taken, as path text; a real signature is a few kilobytes
MAX_DRAWING = 40_000
# Largest absolute value of a coordinate; the drawing area of a client is a few hundred units
MAX_COORDINATE = 100_000
# Numbers a path command takes per set; a command with several sets repeats
ARGUMENTS = {"M": 2, "L": 2, "C": 6, "Q": 4, "Z": 0}
# A token of a path: a command letter or a plain decimal number (no exponent, no sign but "-")
_TOKEN = re.compile(r"\s*(?:([MLCQZ])|(-?\d+(?:\.\d{1,6})?))[\s,]*")


def checked_drawing(value: str | None) -> str:
    """Checks the SVG path of a drawn signature and writes it in one plain form.

    Allowed are the commands ``M``, ``L``, ``C``, ``Q`` and ``Z`` (absolute, upper case) with plain
    decimal numbers, each command with a multiple of its numbers; the path starts with ``M``.
    Nothing else gets through: no markup, no attributes, no script, no references.

    :param value: Path text as sent by a client.
    :return: The path with single spaces, safe to put into an attribute ``d`` of an SVG.
    :raises CommitteeError: for an empty, too long or malformed path.
    """
    text = (value or "").strip()
    if not text:
        raise CommitteeError(_("Die Unterschrift fehlt."), "svg")
    if len(text) > MAX_DRAWING:
        raise CommitteeError(_("Die Unterschrift ist zu groß."), "svg")
    invalid = CommitteeError(_("Die Unterschrift ist keine gültige Zeichnung."), "svg")
    parts: list[str] = []
    command: str | None = None
    numbers = 0
    position = 0
    while position < len(text):
        match = _TOKEN.match(text, position)
        if match is None:
            raise invalid
        position = match.end()
        if match.group(1):
            if command is not None and not _complete(command, numbers):
                raise invalid
            command, numbers = match.group(1), 0
            if not parts and command != "M":
                raise invalid
            parts.append(command)
            continue
        if command is None or ARGUMENTS[command] == 0:
            raise invalid
        if abs(float(match.group(2))) > MAX_COORDINATE:
            raise invalid
        numbers += 1
        parts.append(match.group(2))
    if command is None or not _complete(command, numbers):
        raise invalid
    return " ".join(parts)


def _complete(command: str, numbers: int) -> bool:
    """Tells whether a path command has the numbers it needs.

    :param command: ``M``, ``L``, ``C``, ``Q`` or ``Z``.
    :param numbers: How many numbers followed it.
    :return: ``True`` for a close without numbers, else for one or more full sets of numbers.
    """
    arguments = ARGUMENTS[command]
    if arguments == 0:
        return numbers == 0
    return numbers > 0 and numbers % arguments == 0


# The drawing area of the client (``committee-signature.js``): a drawing is made in these units
# and shown scaled; the stored path never carries the size of a screen
PAD_WIDTH = 600
PAD_HEIGHT = 240
# Room around a drawing when it is shown or printed large enough to read, in drawing units
_MARGIN = 12.0
# A drawing is shown at least this large, so a dot or a short stroke does not blow up
_MIN_EXTENT = 60.0


def safe_drawing(value: str | None) -> str:
    """Gives a stored path back only if it is still a plain path (data could be changed by hand).

    :param value: The stored path, ``None`` for a confirmation.
    :return: The path in its plain form, empty for none or for anything that is no path.
    """
    if not value:
        return ""
    try:
        return checked_drawing(value)
    except CommitteeError:
        return ""


def drawing_commands(path: str) -> list[tuple[str, list[float]]]:
    """Splits a checked path into its commands with their numbers.

    :param path: A path ``checked_drawing`` returned.
    :return: ``(command, numbers)`` per command; a command with several sets is kept whole.
    """
    commands: list[tuple[str, list[float]]] = []
    for token in path.split():
        if token in ARGUMENTS:
            commands.append((token, []))
        elif commands:
            commands[-1][1].append(float(token))
    return commands


def drawing_points(path: str) -> list[tuple[float, float]]:
    """Lists every point a checked path names, end points and control points.

    :param path: A path ``checked_drawing`` returned.
    :return: The ``(x, y)`` pairs in the order of the path.
    """
    points: list[tuple[float, float]] = []
    for _command, numbers in drawing_commands(path):
        points.extend(zip(numbers[0::2], numbers[1::2], strict=False))
    return points


def drawing_bounds(path: str) -> tuple[float, float, float, float]:
    """Finds the box around a drawing, with a margin and a minimum size.

    :param path: A path ``checked_drawing`` returned.
    :return: ``(left, top, width, height)`` in drawing units; the whole pad for an empty path.
    """
    points = drawing_points(path)
    if not points:
        return 0.0, 0.0, float(PAD_WIDTH), float(PAD_HEIGHT)
    xs = [point[0] for point in points]
    ys = [point[1] for point in points]
    width = max(max(xs) - min(xs), _MIN_EXTENT)
    height = max(max(ys) - min(ys), _MIN_EXTENT)
    left = (min(xs) + max(xs)) / 2 - width / 2 - _MARGIN
    top = (min(ys) + max(ys)) / 2 - height / 2 - _MARGIN
    return left, top, width + 2 * _MARGIN, height + 2 * _MARGIN
