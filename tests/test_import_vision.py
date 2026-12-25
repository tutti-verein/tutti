# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the optional vision fallback, with a fake endpoint: off by default, only uncertain
pages and only the header, failures leave the page uncertain, answers stay suggestions."""

import base64
import io
import json
from collections.abc import Callable
from datetime import timedelta
from pathlib import Path

import httpx2
import pymupdf
import pytest
from pydantic import SecretStr
from sqlalchemy import select, update
from sqlalchemy.orm import Session, sessionmaker

from tests.factories import add_member, make_group, make_user
from tests.test_import_recognition import text_pdf
from tutti.config import Settings
from tutti.models import ImportJob, ImportJobStatus, ImportPart, Instrument, Role
from tutti.models.base import utc_now
from tutti.modules.importer import service
from tutti.modules.importer.assignment import Candidate, PageAssignment, load_candidates
from tutti.modules.importer.service import create_job, run_one
from tutti.modules.importer.vision import (
    VISION_CONFIDENCE,
    VisionAnswer,
    VisionClient,
    parse_answer,
    refine,
    vision_enabled,
)

ENDPOINT = "https://vision.example.org/v1"


class FakeEndpoint:
    """Records the requests and answers like an OpenAI-compatible chat endpoint."""

    def __init__(self, content: str | Callable[[], httpx2.Response] = "") -> None:
        """Prepares the answer.

        :param content: Text of the model's message, or a function building the whole response.
        """
        self.content = content
        self.requests: list[httpx2.Request] = []

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        """Answers one request.

        :param request: Request of the vision client.
        :return: The prepared response.
        """
        self.requests.append(request)
        if callable(self.content):
            return self.content()
        return httpx2.Response(
            200, json={"choices": [{"message": {"role": "assistant", "content": self.content}}]}
        )

    def bodies(self) -> list[dict]:
        """Decodes the JSON bodies of the recorded requests.

        :return: One dict per request.
        """
        return [json.loads(r.content) for r in self.requests]


def vision_settings(settings: Settings) -> Settings:
    """Switches the fallback on in a copy of the test settings.

    :param settings: Test settings.
    :return: Settings with endpoint, model and key.
    """
    return settings.model_copy(
        update={
            "import_vision_endpoint": ENDPOINT,
            "import_vision_model": "test-vision",
            "import_vision_api_key": SecretStr("geheim-123"),
        }
    )


@pytest.fixture
def run(
    db_session: Session,
    db_connection,
    settings: Settings,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> Callable[..., tuple[ImportJob, list[ImportPart]]]:
    """Provides a function that processes a synthetic PDF with a fake vision endpoint.

    :param db_session: Database session of the test.
    :param db_connection: Connection with the outer test transaction.
    :param settings: Settings of the app.
    :param tmp_path: Directory for the source PDF.
    :param monkeypatch: Pytest helper.
    :return: Function taking headers, the fake endpoint and whether the fallback is on.
    """
    group = make_group(db_session, "beispiel")
    user = make_user(db_session, "Notenwart")
    add_member(db_session, group, user, Role.EDITOR)
    factory = sessionmaker(
        bind=db_connection, join_transaction_mode="create_savepoint", expire_on_commit=False
    )

    def go(headers: list[str], endpoint: FakeEndpoint, *, enabled: bool = True):
        used = vision_settings(settings) if enabled else settings
        monkeypatch.setattr(
            service,
            "VisionClient",
            lambda s: VisionClient(s, httpx2.Client(transport=httpx2.MockTransport(endpoint))),
        )
        monkeypatch.setattr(service, "run_tesseract", lambda png: "")
        path = text_pdf(tmp_path / "satz.pdf", headers)
        job = create_job(
            db_session, used, group.id, user.id, "satz.pdf", io.BytesIO(path.read_bytes())
        )
        run_one(factory, used)
        db_session.refresh(job)
        parts = list(
            db_session.scalars(
                select(ImportPart).where(ImportPart.job_id == job.id).order_by(ImportPart.position)
            )
        )
        return job, parts

    return go


@pytest.fixture
def candidates(db_session: Session) -> list[Candidate]:
    """Loads the instruments of the base list.

    :param db_session: Database session of the test.
    :return: The candidates.
    """
    return load_candidates(db_session)


def instrument_name(db: Session, part: ImportPart) -> str | None:
    """Names the instrument of a part.

    :param db: Database session.
    :param part: The part.
    :return: The name or ``None``.
    """
    return db.get(Instrument, part.instrument_id).name if part.instrument_id else None


# --- switch ----------------------------------------------------------------------------------


def test_it_is_off_by_default(settings: Settings) -> None:
    assert settings.import_vision_endpoint == "" and not vision_enabled(settings)
    assert vision_enabled(vision_settings(settings))
    assert not vision_enabled(settings.model_copy(update={"import_vision_endpoint": ENDPOINT}))


def test_nothing_is_sent_when_it_is_off(run, db_session: Session) -> None:
    endpoint = FakeEndpoint('{"instrument": "Posaune", "part_number": null}')

    job, parts = run(["Titel", "Unleserlich"], endpoint, enabled=False)

    assert endpoint.requests == []
    assert job.status is ImportJobStatus.DONE
    assert all(p.uncertain and not p.vision_suggested for p in parts)


# --- what is sent ----------------------------------------------------------------------------


def test_only_uncertain_pages_are_sent_not_sure_ones_or_follow_up_pages(run) -> None:
    endpoint = FakeEndpoint('{"instrument": "Tuba", "part_number": null}')

    run(["Posaune", "", "Posuane", "", "Egal wie"], endpoint)

    # page 1 is sure, page 2 only continues it, page 3 is a typo (uncertain), page 4 continues
    # page 3, page 5 has no name at all but follows an assigned page, so it continues too
    assert len(endpoint.requests) == 1


def test_only_the_header_band_is_sent_with_the_instrument_list_and_key(run) -> None:
    endpoint = FakeEndpoint('{"instrument": "Tuba", "part_number": null}')

    run(["Posuane"], endpoint)

    request = endpoint.requests[0]
    body = endpoint.bodies()[0]
    assert str(request.url) == f"{ENDPOINT}/chat/completions"
    assert request.headers["authorization"] == "Bearer geheim-123"
    assert body["model"] == "test-vision"
    content = body["messages"][0]["content"]
    assert "Posaune" in content[0]["text"] and "Tuba" in content[0]["text"]
    image = base64.b64decode(content[1]["image_url"]["url"].split(",", 1)[1])
    pixmap = pymupdf.Pixmap(image)
    # A4 at 150 dpi is 1240 x 1754 pixels, a quarter of the height is the header
    assert 1200 <= pixmap.width <= 1260 and pixmap.height < 0.3 * 1754


def test_no_key_means_no_authorization_header(
    settings: Settings, candidates: list[Candidate]
) -> None:
    endpoint = FakeEndpoint('{"instrument": "Tuba", "part_number": null}')
    open_settings = vision_settings(settings).model_copy(
        update={"import_vision_api_key": SecretStr("")}
    )
    client = VisionClient(open_settings, httpx2.Client(transport=httpx2.MockTransport(endpoint)))

    client.ask(b"png", candidates)

    assert "authorization" not in endpoint.requests[0].headers


# --- what comes back -------------------------------------------------------------------------


def test_the_answer_is_a_suggestion_that_stays_uncertain(run, db_session: Session) -> None:
    endpoint = FakeEndpoint('{"instrument": "Posaune", "part_number": 2}')

    job, parts = run(["Unleserliches Gekritzel"], endpoint)

    assert [(instrument_name(db_session, p), p.part) for p in parts] == [("Posaune", "2")]
    assert parts[0].vision_suggested and parts[0].uncertain
    assert parts[0].confidence == VISION_CONFIDENCE < 0.9


def test_the_answer_reaches_the_follow_up_pages(run, db_session: Session) -> None:
    endpoint = FakeEndpoint('{"instrument": "Posaune", "part_number": 1}')

    _, parts = run(["Kauderwelsch", "", ""], endpoint)

    assert len(parts) == 1 and parts[0].pages == [1, 2, 3] and parts[0].vision_suggested


def test_answer_with_text_around_the_json_is_read(run, db_session: Session) -> None:
    endpoint = FakeEndpoint('Sure! ```json\n{"instrument": "Tuba", "part_number": null}\n```')

    _, parts = run(["Kauderwelsch"], endpoint)

    assert instrument_name(db_session, parts[0]) == "Tuba"


@pytest.mark.parametrize(
    "answer",
    [
        '{"instrument": "Alphorn", "part_number": 1}',  # not on the list
        '{"instrument": null, "part_number": null}',
        "I cannot tell",
        "{kaputt",
        "[1, 2]",
        "",
    ],
)
def test_unusable_answers_leave_the_page_as_it_was(run, db_session: Session, answer: str) -> None:
    job, parts = run(["Kauderwelsch"], FakeEndpoint(answer))

    assert job.status is ImportJobStatus.DONE
    assert parts[0].instrument_id is None and parts[0].uncertain and not parts[0].vision_suggested


@pytest.mark.parametrize(
    "response",
    [
        lambda: httpx2.Response(500),
        lambda: httpx2.Response(200, json={"unexpected": True}),
        lambda: httpx2.Response(200, text="not json at all"),
        lambda: httpx2.Response(200, json={"choices": [{"message": {"content": None}}]}),
    ],
    ids=["server error", "wrong shape", "no json", "empty content"],
)
def test_errors_of_the_endpoint_fall_back_to_uncertain(run, response) -> None:
    job, parts = run(["Kauderwelsch"], FakeEndpoint(response))

    assert job.status is ImportJobStatus.DONE
    assert parts[0].instrument_id is None and parts[0].uncertain


def test_timeout_falls_back_to_uncertain(run) -> None:
    def timeout() -> httpx2.Response:
        raise httpx2.ReadTimeout("too slow")

    job, parts = run(["Kauderwelsch", "Noch eins"], FakeEndpoint(timeout))

    assert job.status is ImportJobStatus.DONE
    assert all(p.instrument_id is None and p.uncertain for p in parts)


def test_each_slow_page_is_a_sign_of_life(run, db_session: Session) -> None:
    """Many answers near the time limit never let the job look like one of a dead worker (#1085)."""
    ages: list[timedelta] = []

    class SlowEndpoint(FakeEndpoint):
        """Lets ten minutes pass with every answer."""

        def __call__(self, request: httpx2.Request) -> httpx2.Response:
            """Notes the age of the last sign of life and makes it old.

            :param request: The request.
            :return: The answer.
            """
            ages.append(utc_now() - db_session.scalar(select(ImportJob.heartbeat_at)))
            db_session.execute(
                update(ImportJob)
                .values(heartbeat_at=utc_now() - timedelta(minutes=10))
                .execution_options(synchronize_session=False)
            )
            db_session.commit()
            return super().__call__(request)

    run(["Titel", "Unleserlich", "Auch nicht"], SlowEndpoint('{"instrument": "Posaune"}'))

    assert len(ages) > 1 and max(ages) < timedelta(minutes=1)


def test_a_failing_page_does_not_stop_the_next_one(run, db_session: Session) -> None:
    calls = []

    def flaky() -> httpx2.Response:
        calls.append(1)
        if len(calls) == 1:
            return httpx2.Response(503)
        return httpx2.Response(
            200, json={"choices": [{"message": {"content": '{"instrument": "Tuba"}'}}]}
        )

    _, parts = run(["Kauderwelsch", "Anderes Gekritzel"], FakeEndpoint(flaky))

    # The first page stays open, the second is a suggestion; page 1 has no predecessor to join
    assert [p.vision_suggested for p in parts] == [False, True]


# --- the answer parser -----------------------------------------------------------------------


def test_parse_answer_maps_names_and_synonyms(candidates: list[Candidate]) -> None:
    by_name = parse_answer('{"instrument": "Trompete", "part_number": 2}', candidates)
    by_synonym = parse_answer('{"instrument": "trumpet", "part_number": 1}', candidates)

    assert by_name.candidate.name == by_synonym.candidate.name == "Trompete"
    assert (by_name.part_number, by_synonym.part_number) == (2, 1)


@pytest.mark.parametrize("number", ['"zwei"', "0", "-1", "100", "true", "2.5", "null"])
def test_implausible_part_numbers_are_dropped(candidates: list[Candidate], number: str) -> None:
    answer = parse_answer(f'{{"instrument": "Posaune", "part_number": {number}}}', candidates)

    assert answer is not None and answer.part_number is None


def test_score_takes_no_part_number(candidates: list[Candidate]) -> None:
    score = next(c for c in candidates if c.is_score)

    answer = parse_answer(json.dumps({"instrument": score.name, "part_number": 2}), candidates)

    assert answer is not None and answer.part_number is None


# --- tuning (#282) ---------------------------------------------------------------------------


def by_name(candidates: list[Candidate], name: str) -> Candidate:
    """Picks a candidate by instrument name.

    :param candidates: Candidates.
    :param name: Instrument name.
    :return: The candidate.
    """
    return next(c for c in candidates if c.name == name)


def test_follow_up_page_keeps_the_tuning_of_the_page_before(candidates: list[Candidate]) -> None:
    trumpet = by_name(candidates, "Trompete")
    assignments = [
        PageAssignment(1, trumpet.instrument_id, 1, 0.95, "header", "B"),
        PageAssignment(2, trumpet.instrument_id, 1, 0.9, "inherited", None),
    ]

    result, _ = refine(assignments, candidates, lambda page: None)

    assert [a.tuning for a in result] == ["B", "B"]


def test_vision_answer_for_the_same_instrument_keeps_the_tuning(
    candidates: list[Candidate],
) -> None:
    clarinet = by_name(candidates, "Klarinette")
    assignments = [PageAssignment(1, clarinet.instrument_id, 2, 0.3, "header", "Es")]

    result, suggested = refine(assignments, candidates, lambda page: VisionAnswer(clarinet, 2))

    assert suggested == {1}
    assert result[0].instrument_id == clarinet.instrument_id and result[0].tuning == "Es"


def test_vision_answer_for_another_instrument_gets_no_tuning(
    candidates: list[Candidate],
) -> None:
    clarinet = by_name(candidates, "Klarinette")
    trombone = by_name(candidates, "Posaune")
    assignments = [PageAssignment(1, clarinet.instrument_id, 2, 0.3, "header", "Es")]

    result, _ = refine(assignments, candidates, lambda page: VisionAnswer(trombone, 1))

    assert result[0].instrument_id == trombone.instrument_id and result[0].tuning is None
