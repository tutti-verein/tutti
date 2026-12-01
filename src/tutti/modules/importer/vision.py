# SPDX-License-Identifier: AGPL-3.0-or-later
"""Optional vision fallback for pages the text recognition could not assign.

Bad scans defeat both the text layer and OCR. If ``IMPORT_VISION_ENDPOINT`` names an
OpenAI-compatible chat endpoint, the header crop of each *uncertain* page is sent there with the
list of known instruments, and the answer becomes a suggestion for that page. This is off by
default and never built in for one provider: nothing leaves the server unless the operator sets the
variables (see the privacy note in docs/profilbilder.md, pages are sent to that service then).

The answer is only a suggestion. It keeps the page below the confidence threshold, so the review
still flags it, and it marks the part as suggested by vision. A timeout, an error, an answer that is
not JSON or one that names an unknown instrument leave the page exactly as it was, uncertain.
"""

import base64
import json
import logging
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from pathlib import Path

import httpx2
import pymupdf

from tutti.config import Settings
from tutti.modules.importer.assignment import (
    CONFIDENCE_THRESHOLD,
    INHERIT_FACTOR,
    MAX_PART_NUMBER,
    Candidate,
    PageAssignment,
    normalize,
)
from tutti.modules.importer.recognition import HEADER_FRACTION

logger = logging.getLogger(__name__)

VISION_DPI = 150
# Stays under the threshold on purpose: a picture model's guess must still be looked at
VISION_CONFIDENCE = round(CONFIDENCE_THRESHOLD - 0.05, 3)
VISION_ORIGIN = "vision"
JSON_OBJECT = re.compile(r"\{.*?\}", re.DOTALL)

PROMPT = (
    "This is the top part of one page of sheet music for a wind band. Which instrument part is it "
    "for, and which part number (for example 2 for 'Trumpet 2')? Choose the instrument only from "
    "this list: {names}. Answer with JSON only: "
    '{{"instrument": "<name from the list or null>", "part_number": <number or null>}}.'
)


@dataclass(frozen=True)
class VisionAnswer:
    """What the vision endpoint said about one page.

    :param candidate: The instrument of the list it named.
    :param part_number: Part number, ``None`` when none or implausible.
    """

    candidate: Candidate
    part_number: int | None


def vision_enabled(settings: Settings) -> bool:
    """Tells whether the fallback is configured; the endpoint is the switch.

    :param settings: Settings of the app.
    :return: ``True`` when an endpoint and a model are set.
    """
    return bool(settings.import_vision_endpoint.strip() and settings.import_vision_model.strip())


def render_header_png(pdf: Path, page_number: int, rotation: int) -> bytes:
    """Renders only the header band of a page, turned the way text recognition read it.

    :param pdf: The uploaded PDF.
    :param page_number: 1-based page number.
    :param rotation: Degrees clockwise that made the page readable (0 for most pages).
    :return: PNG of the top band.
    """
    with pymupdf.open(pdf) as document:
        page = document[page_number - 1]
        if rotation:
            page.set_rotation((page.rotation + rotation) % 360)
        rect = page.rect
        band = pymupdf.Rect(rect.x0, rect.y0, rect.x1, rect.y0 + rect.height * HEADER_FRACTION)
        return page.get_pixmap(dpi=VISION_DPI, clip=band, colorspace=pymupdf.csGRAY).tobytes("png")


def parse_answer(text: str, candidates: Sequence[Candidate]) -> VisionAnswer | None:
    """Reads the model's answer, tolerating text around the JSON.

    :param text: Content of the model's message.
    :param candidates: The instruments that were offered.
    :return: The answer, ``None`` for anything that is no valid choice from the list.
    """
    for found in JSON_OBJECT.findall(text or ""):
        try:
            data = json.loads(found)
        except ValueError:
            continue
        name = data.get("instrument") if isinstance(data, dict) else None
        if not isinstance(name, str):
            continue
        wanted = normalize(name)
        candidate = next(
            (c for c in candidates if wanted and wanted in {normalize(c.name), *c.aliases}), None
        )
        if candidate is None:
            return None
        number = data.get("part_number")
        valid = isinstance(number, int) and not isinstance(number, bool)
        part_number = number if valid and 1 <= number <= MAX_PART_NUMBER else None
        return VisionAnswer(candidate, None if candidate.is_score else part_number)
    return None


class VisionClient:
    """Asks the configured endpoint about a header image."""

    def __init__(self, settings: Settings, http: httpx2.Client | None = None) -> None:
        """Prepares the client; no request is made before ``ask``.

        :param settings: Settings with endpoint, model, key and timeout.
        :param http: HTTP client, tests pass one with a fake transport.
        """
        self.settings = settings
        self.http = http or httpx2.Client(timeout=settings.import_vision_timeout_seconds)

    def ask(self, png: bytes, candidates: Sequence[Candidate]) -> VisionAnswer | None:
        """Sends the header image and the instrument list, returns the parsed suggestion.

        :param png: Header crop of the page.
        :param candidates: Instruments to choose from.
        :return: The suggestion, ``None`` on any failure (the page stays uncertain).
        """
        settings = self.settings
        names = ", ".join(c.name for c in candidates)
        image = "data:image/png;base64," + base64.b64encode(png).decode()
        headers = {}
        key = settings.import_vision_api_key.get_secret_value()
        if key:
            headers["Authorization"] = f"Bearer {key}"
        body = {
            "model": settings.import_vision_model,
            "temperature": 0,
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": PROMPT.format(names=names)},
                        {"type": "image_url", "image_url": {"url": image}},
                    ],
                }
            ],
        }
        url = settings.import_vision_endpoint.rstrip("/") + "/chat/completions"
        try:
            response = self.http.post(url, json=body, headers=headers)
            response.raise_for_status()
            content = response.json()["choices"][0]["message"]["content"]
        except (httpx2.HTTPError, ValueError, KeyError, IndexError, TypeError) as error:
            logger.warning("Vision fallback failed: %r", error)
            return None
        return parse_answer(content if isinstance(content, str) else "", candidates)


def refine(
    assignments: Sequence[PageAssignment],
    candidates: Sequence[Candidate],
    ask_page: Callable[[int], VisionAnswer | None],
) -> tuple[list[PageAssignment], set[int]]:
    """Lets the vision answer replace the uncertain pages and carries it to follow-up pages.

    :param assignments: Assignments from the text recognition.
    :param candidates: Instruments.
    :param ask_page: Function taking a page number and returning a ``VisionAnswer`` or ``None``;
        called only for pages that are uncertain and not mere continuations.
    :return: New assignments and the page numbers that got an instrument from vision.
    """
    result: list[PageAssignment] = []
    suggested: set[int] = set()
    previous: PageAssignment | None = None
    for assignment in assignments:
        current = assignment
        if assignment.origin == "inherited" and previous is not None and previous.instrument_id:
            # A continuation follows whatever the page before turned out to be
            current = replace(
                assignment,
                instrument_id=previous.instrument_id,
                part_number=previous.part_number,
                tuning=previous.tuning,
                confidence=round(previous.confidence * INHERIT_FACTOR, 3),
            )
            if previous.page_number in suggested or previous.origin == VISION_ORIGIN:
                suggested.add(assignment.page_number)
        elif assignment.uncertain:
            answer = ask_page(assignment.page_number)
            if answer is not None:
                current = PageAssignment(
                    assignment.page_number,
                    answer.candidate.instrument_id,
                    answer.part_number,
                    VISION_CONFIDENCE,
                    VISION_ORIGIN,
                    # The vision answer names no tuning; one read for the same instrument stays
                    assignment.tuning
                    if answer.candidate.instrument_id == assignment.instrument_id
                    else None,
                )
                suggested.add(assignment.page_number)
        result.append(current)
        previous = current
    return result, suggested
