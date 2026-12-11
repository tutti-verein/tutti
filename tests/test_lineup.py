# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the lineup of a score set and the status calculated from it (#167)."""

from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp, bearer, use_fake_idp
from tests.factories import add_member, make_group, make_score_set, make_user
from tests.helpers import log_in
from tests.test_score_files import instrument_named, make_pdf, upload
from tutti.config import Settings
from tutti.models import (
    Group,
    Role,
    ScoreFile,
    ScoreFileRole,
    ScoreSet,
    ScoreSetStatus,
    User,
)
from tutti.modules.noten.scores.lineup import (
    LineupError,
    LineupInput,
    lineup_from_files,
    lineup_gaps,
    lineup_status,
    parse_parts,
    parts_from_count,
    parts_overview,
    set_lineup,
)

BASE = "/g/beispiel/scores"


@pytest.fixture
def group(db_session: Session) -> Group:
    """Creates the group ``beispiel``.

    :param db_session: Database session of the test.
    :return: The group.
    """
    return make_group(db_session, "beispiel")


@pytest.fixture
def score_set(db_session: Session, group: Group) -> ScoreSet:
    """Creates a score set that stands on ``incomplete`` by hand.

    :param db_session: Database session of the test.
    :param group: The group.
    :return: The score set.
    """
    return make_score_set(db_session, group, "Böhmischer Traum", status=ScoreSetStatus.INCOMPLETE)


@pytest.fixture
def editor(db_session: Session, group: Group) -> User:
    """Creates an editor of the group.

    :param db_session: Database session of the test.
    :param group: The group.
    :return: The editor.
    """
    user = make_user(db_session, "Edda")
    add_member(db_session, group, user, Role.EDITOR)
    return user


def add_file(
    db: Session,
    score_set: ScoreSet,
    name: str,
    part: str | int | None = None,
    tuning: str | None = None,
) -> ScoreFile:
    """Adds a part file row (no PDF on disk) to a score set.

    :param db: Database session.
    :param score_set: Target score set.
    :param name: Instrument name.
    :param part: Part designation or ``None``.
    :param tuning: Tuning or ``None``.
    :return: The file.
    """
    part = None if part is None else str(part)
    instrument = instrument_named(db, name)
    score_file = ScoreFile(
        score_set_id=score_set.id,
        role=ScoreFileRole.SCORE if instrument.is_score else ScoreFileRole.PART,
        instrument_id=instrument.id,
        tuning=tuning,
        part=part,
        stored_name=f"{name}-{tuning}-{part}.pdf",
        sha256=f"{name}-{tuning}-{part}".ljust(64, "0"),
        size_bytes=1,
        page_count=1,
    )
    db.add(score_file)
    db.commit()
    db.refresh(score_set)
    return score_file


def lineup(db: Session, score_set: ScoreSet, *lines: tuple[str, int]) -> None:
    """Sets the lineup of a score set by instrument names, all lines in tuning B.

    :param db: Database session.
    :param score_set: The score set.
    :param lines: Pairs of instrument name and part count.
    """
    set_lineup(
        db,
        score_set,
        [
            LineupInput(instrument_named(db, n).id, "B", tuple(parts_from_count(c)))
            for n, c in lines
        ],
    )


# --- the calculation -----------------------------------------------------------------------


def test_without_lineup_the_status_stays_as_set(db_session: Session, score_set: ScoreSet) -> None:
    add_file(db_session, score_set, "Horn", 1, "F")

    assert lineup_status(score_set) is None
    assert score_set.status is ScoreSetStatus.INCOMPLETE


def test_complete_when_every_part_is_there(db_session: Session, score_set: ScoreSet) -> None:
    lineup(db_session, score_set, ("Trompete", 3), ("Posaune", 1))
    for number in (1, 2, 3):
        add_file(db_session, score_set, "Trompete", number, "B")
    add_file(db_session, score_set, "Posaune", None)

    assert lineup_status(score_set) is ScoreSetStatus.COMPLETE


def test_incomplete_names_what_is_missing(db_session: Session, score_set: ScoreSet) -> None:
    lineup(db_session, score_set, ("Trompete", 3), ("Posaune", 1))
    add_file(db_session, score_set, "Trompete", 1, "B")
    add_file(db_session, score_set, "Trompete", 3, "B")

    gaps = {g.entry.instrument.name: g for g in lineup_gaps(score_set)}

    assert lineup_status(score_set) is ScoreSetStatus.INCOMPLETE
    assert gaps["Trompete"].missing == ["2"]
    assert gaps["Trompete"].description == "Stimme 2 fehlt"
    assert gaps["Posaune"].missing == ["1"] and gaps["Posaune"].description == "fehlt"


def test_missing_when_no_wanted_instrument_has_a_file(
    db_session: Session, score_set: ScoreSet
) -> None:
    lineup(db_session, score_set, ("Trompete", 2))
    add_file(db_session, score_set, "Tuba", 1)  # not in the lineup

    assert lineup_status(score_set) is ScoreSetStatus.MISSING


def test_a_file_without_number_covers_all_parts_of_its_instrument(
    db_session: Session, score_set: ScoreSet
) -> None:
    lineup(db_session, score_set, ("Trompete", 3))
    add_file(db_session, score_set, "Trompete", None, "B")

    assert lineup_status(score_set) is ScoreSetStatus.COMPLETE


def test_one_part_line_accepts_any_number(db_session: Session, score_set: ScoreSet) -> None:
    lineup(db_session, score_set, ("Posaune", 1))
    add_file(db_session, score_set, "Posaune", 2)

    assert lineup_status(score_set) is ScoreSetStatus.COMPLETE


def test_a_score_always_counts_one(db_session: Session, score_set: ScoreSet) -> None:
    score = instrument_named(db_session, "Partitur/Direktion")
    set_lineup(db_session, score_set, [LineupInput(score.id, None, ("1", "2", "3", "4", "5"))])

    assert [e.parts for e in score_set.lineup] == [[]]


def test_invalid_lineups_are_refused_and_change_nothing(
    db_session: Session, score_set: ScoreSet
) -> None:
    horn = instrument_named(db_session, "Horn").id
    lineup(db_session, score_set, ("Posaune", 1))

    for bad in (
        [LineupInput(horn, "F"), LineupInput(horn, "f", ("1", "2"))],
        [LineupInput(horn, "F" * 21)],
        [LineupInput(horn, "F", tuple(str(n) for n in range(1, 101)))],
        [LineupInput(score_set.id)],  # not an instrument
    ):
        with pytest.raises(LineupError):
            set_lineup(db_session, score_set, bad)
        db_session.rollback()

    assert [e.instrument.name for e in score_set.lineup] == ["Posaune"]


def test_lineup_from_files_uses_the_highest_number(
    db_session: Session, score_set: ScoreSet
) -> None:
    add_file(db_session, score_set, "Trompete", 1, "B")
    add_file(db_session, score_set, "Trompete", 3, "B")
    add_file(db_session, score_set, "Posaune", None)

    result = {line.instrument_id: line for line in lineup_from_files(score_set)}

    assert result[instrument_named(db_session, "Trompete").id].parts == ["1", "2", "3"]
    assert result[instrument_named(db_session, "Posaune").id].parts == []


# --- upload and delete keep the status up to date ---------------------------------------------


def test_upload_and_delete_move_the_status(
    client: TestClient, settings: Settings, db_session: Session, score_set: ScoreSet, editor: User
) -> None:
    lineup(db_session, score_set, ("Posaune", 1))
    assert score_set.status is ScoreSetStatus.MISSING
    log_in(client, editor, settings)

    upload(client, score_set, make_pdf(), instrument_named(db_session, "Posaune"))
    db_session.refresh(score_set)
    assert score_set.status is ScoreSetStatus.COMPLETE

    stored = db_session.scalar(select(ScoreFile))
    client.post(f"{BASE}/{score_set.id}/files/{stored.id}/delete")
    db_session.refresh(score_set)
    assert score_set.status is ScoreSetStatus.MISSING


# --- web ----------------------------------------------------------------------------------------


def test_detail_shows_the_lineup_with_gaps(
    client: TestClient, settings: Settings, db_session: Session, score_set: ScoreSet, editor: User
) -> None:
    lineup(db_session, score_set, ("Trompete", 2))
    add_file(db_session, score_set, "Trompete", 1, "B")
    log_in(client, editor, settings)

    page = client.get(f"{BASE}/{score_set.id}").text

    assert "Besetzung" in page and "Stimme 2 fehlt" in page
    assert "Der Status wird aus der Besetzung berechnet" in page


def test_editor_builds_the_lineup_with_the_forms(
    client: TestClient, settings: Settings, db_session: Session, score_set: ScoreSet, editor: User
) -> None:
    trumpet = instrument_named(db_session, "Trompete")
    log_in(client, editor, settings)

    client.post(
        f"{BASE}/{score_set.id}/lineup", data={"instrument_id": str(trumpet.id), "part_count": "3"}
    )
    client.post(
        f"{BASE}/{score_set.id}/lineup", data={"instrument_id": str(trumpet.id), "part_count": "2"}
    )
    db_session.refresh(score_set)
    assert [(e.instrument.name, e.parts) for e in score_set.lineup] == [("Trompete", ["1", "2"])]

    client.post(f"{BASE}/{score_set.id}/lineup/{trumpet.id}/delete")
    db_session.refresh(score_set)
    assert score_set.lineup == []


def test_lineup_change_redirects_to_the_parts_overview(
    client: TestClient, settings: Settings, db_session: Session, score_set: ScoreSet, editor: User
) -> None:
    trumpet = instrument_named(db_session, "Trompete")
    log_in(client, editor, settings)

    response = client.post(
        f"{BASE}/{score_set.id}/lineup",
        data={"instrument_id": str(trumpet.id), "part_count": "2"},
        follow_redirects=False,
    )

    assert response.headers["location"] == f"{BASE}/{score_set.id}?voices=all#parts-heading"


def test_lineup_from_files_button(
    client: TestClient, settings: Settings, db_session: Session, score_set: ScoreSet, editor: User
) -> None:
    add_file(db_session, score_set, "Trompete", 1, "B")
    add_file(db_session, score_set, "Trompete", 2, "B")
    log_in(client, editor, settings)

    client.post(f"{BASE}/{score_set.id}/lineup/from-files")

    db_session.refresh(score_set)
    assert [(e.instrument.name, e.parts) for e in score_set.lineup] == [("Trompete", ["1", "2"])]
    assert score_set.status is ScoreSetStatus.COMPLETE


def test_members_may_not_change_the_lineup(
    client: TestClient, settings: Settings, db_session: Session, group: Group, score_set: ScoreSet
) -> None:
    member = make_user(db_session, "Max")
    add_member(db_session, group, member, Role.MEMBER)
    posaune = instrument_named(db_session, "Posaune")
    log_in(client, member, settings)

    response = client.post(
        f"{BASE}/{score_set.id}/lineup", data={"instrument_id": str(posaune.id), "part_count": "1"}
    )

    assert response.status_code == 403
    db_session.refresh(score_set)
    assert score_set.lineup == []


def test_foreign_score_set_gives_404(
    client: TestClient, settings: Settings, db_session: Session, editor: User
) -> None:
    other = make_group(db_session, "musterhausen", "Brassband Musterhausen")
    foreign = make_score_set(db_session, other, "Fremd")
    posaune = instrument_named(db_session, "Posaune")
    log_in(client, editor, settings)

    response = client.post(
        f"{BASE}/{foreign.id}/lineup", data={"instrument_id": str(posaune.id), "part_count": "1"}
    )

    assert response.status_code == 404


def test_edit_form_does_not_override_a_calculated_status(
    client: TestClient, settings: Settings, db_session: Session, score_set: ScoreSet, editor: User
) -> None:
    lineup(db_session, score_set, ("Posaune", 1))
    log_in(client, editor, settings)

    form_page = client.get(f"{BASE}/{score_set.id}/edit").text
    client.post(
        f"{BASE}/{score_set.id}/edit", data={"title": "Böhmischer Traum", "status": "complete"}
    )

    db_session.refresh(score_set)
    assert "aus der Besetzung berechnet" in form_page and 'name="status"' not in form_page
    assert score_set.status is ScoreSetStatus.MISSING


# --- API ----------------------------------------------------------------------------------------


def test_api_lineup_roundtrip(
    client: TestClient,
    app: FastAPI,
    settings: Settings,
    db_session: Session,
    score_set: ScoreSet,
    editor: User,
) -> None:
    idp = FakeIdp()
    use_fake_idp(app, settings, idp)
    headers = bearer(idp.token(sub=editor.oidc_subject, email=editor.email))
    url = f"/api/v1/g/beispiel/scores/{score_set.id}"
    trumpet = str(instrument_named(db_session, "Trompete").id)
    add_file(db_session, score_set, "Trompete", 1, "B")

    put = client.put(
        f"{url}/lineup",
        json={"lines": [{"instrument_id": trumpet, "part_count": 2}]},
        headers=headers,
    )
    # A client that sends the detail back with a stale status must not break the calculation
    edited = client.put(
        url, json={"title": "Böhmischer Traum", "status": "complete"}, headers=headers
    )
    twice = client.put(
        f"{url}/lineup",
        json={"lines": [{"instrument_id": trumpet}, {"instrument_id": trumpet}]},
        headers=headers,
    )
    cleared = client.put(f"{url}/lineup", json={"lines": []}, headers=headers)

    assert put.status_code == 200
    assert put.json()["status"] == "incomplete"
    assert put.json()["lineup"] == [
        {
            "instrument_id": trumpet,
            "instrument": "Trompete",
            "tuning": None,
            "parts": ["1", "2"],
            "part_count": 2,
            "missing_parts": ["2"],
            "missing": [2],
        }
    ]
    assert edited.json()["status"] == "incomplete"
    assert twice.status_code == 422
    assert cleared.json()["lineup"] == []


def test_api_from_files_and_member_cannot_write(
    client: TestClient,
    app: FastAPI,
    settings: Settings,
    db_session: Session,
    group: Group,
    score_set: ScoreSet,
) -> None:
    idp = FakeIdp()
    use_fake_idp(app, settings, idp)
    member = make_user(db_session, "Max")
    add_member(db_session, group, member, Role.MEMBER)
    headers = bearer(idp.token(sub=member.oidc_subject, email=member.email))
    url = f"/api/v1/g/beispiel/scores/{score_set.id}"

    assert client.put(f"{url}/lineup", json={"lines": []}, headers=headers).status_code == 403
    assert client.post(f"{url}/lineup/from-files", headers=headers).status_code == 403


# --- tuning per part (#282) -----------------------------------------------------------------


def clarinet_lines(db: Session, *tunings: tuple[str, tuple[str, ...]]) -> list[LineupInput]:
    """Builds clarinet lines for the given tunings and parts.

    :param db: Database session.
    :param tunings: Pairs of tuning and part designations.
    :return: The lines.
    """
    clarinet = instrument_named(db, "Klarinette").id
    return [LineupInput(clarinet, tuning, parts) for tuning, parts in tunings]


def test_one_instrument_in_two_tunings_has_two_lines(
    db_session: Session, score_set: ScoreSet
) -> None:
    """The same instrument may stand once per tuning, each line is checked on its own."""
    set_lineup(db_session, score_set, clarinet_lines(db_session, ("B", ("1", "2")), ("Es", ())))
    add_file(db_session, score_set, "Klarinette", 1, "B")
    add_file(db_session, score_set, "Klarinette", 2, "B")

    gaps = {g.entry.tuning: g for g in lineup_gaps(score_set)}

    assert sorted(gaps) == ["B", "Es"]
    assert gaps["B"].complete
    assert gaps["Es"].missing == ["1"] and gaps["Es"].description == "fehlt"
    assert lineup_status(score_set) is ScoreSetStatus.INCOMPLETE


def test_same_instrument_and_tuning_twice_is_refused(
    db_session: Session, score_set: ScoreSet
) -> None:
    """A second line of the same instrument and tuning (whatever the case) is an error."""
    with pytest.raises(LineupError, match="je Stimmung nur einmal"):
        set_lineup(
            db_session, score_set, clarinet_lines(db_session, ("Es", ()), ("es", ("1", "2")))
        )


def test_combined_file_covers_both_parts(db_session: Session, score_set: ScoreSet) -> None:
    """A file called "1+2" counts for the parts 1 and 2 of a line."""
    set_lineup(db_session, score_set, clarinet_lines(db_session, ("B", ("1", "2", "3"))))
    add_file(db_session, score_set, "Klarinette", "1+2", "B")

    gap = lineup_gaps(score_set)[0]

    assert gap.missing == ["3"]
    assert gap.description == "Stimme 3 fehlt"


def test_several_missing_parts_use_the_plural(db_session: Session, score_set: ScoreSet) -> None:
    """Two missing parts read "Stimmen 2, Solo fehlen"."""
    set_lineup(db_session, score_set, clarinet_lines(db_session, ("B", ("1", "2", "Solo"))))
    add_file(db_session, score_set, "Klarinette", 1, "B")

    assert lineup_gaps(score_set)[0].description == "Stimmen 2, Solo fehlen"


def test_file_without_tuning_counts_for_a_line_with_tuning(
    db_session: Session, score_set: ScoreSet
) -> None:
    """A file without tuning agrees with every tuning of its instrument."""
    set_lineup(db_session, score_set, clarinet_lines(db_session, ("B", ("1", "2"))))
    add_file(db_session, score_set, "Klarinette", 1)
    add_file(db_session, score_set, "Klarinette", 2)

    assert lineup_status(score_set) is ScoreSetStatus.COMPLETE


def test_file_of_another_tuning_does_not_count(db_session: Session, score_set: ScoreSet) -> None:
    """A file in Es does not fill a line in B."""
    set_lineup(db_session, score_set, clarinet_lines(db_session, ("B", ())))
    add_file(db_session, score_set, "Klarinette", None, "Es")

    assert lineup_gaps(score_set)[0].missing == ["1"]
    assert lineup_status(score_set) is ScoreSetStatus.INCOMPLETE


def test_lineup_from_files_splits_by_tuning(db_session: Session, score_set: ScoreSet) -> None:
    """The lineup derived from files has one line per tuning, a "1+2" file gives 1 and 2."""
    add_file(db_session, score_set, "Klarinette", "1+2", "B")
    add_file(db_session, score_set, "Klarinette", None, "Es")

    lines = {line.tuning: line for line in lineup_from_files(score_set)}

    assert lines["B"].parts == ["1", "2"]
    assert lines["Es"].parts == []


def test_lineup_normalises_tuning_and_parts(db_session: Session, score_set: ScoreSet) -> None:
    """Tuning "Bb" is stored as B, "02" as 2 and a single part "1" as no parts."""
    set_lineup(db_session, score_set, clarinet_lines(db_session, ("Bb", ("02", "1"))))
    entry = score_set.lineup[0]

    assert (entry.tuning, entry.parts) == ("B", ["1", "2"])

    set_lineup(db_session, score_set, clarinet_lines(db_session, ("in Es", ("1",))))
    assert (score_set.lineup[0].tuning, score_set.lineup[0].parts) == ("Es", [])


def test_parts_from_count_and_parse_parts() -> None:
    """A count gives numbered parts, text gives the typed designations."""
    assert parts_from_count(1) == [] and parts_from_count(3) == ["1", "2", "3"]
    assert parse_parts("3") == ["1", "2", "3"]
    assert parse_parts("1, 2; Solo") == ["1", "2", "Solo"]
    assert parse_parts("Solo") == ["Solo"]
    assert parse_parts("", None) == []
    assert parse_parts("  ", 2) == ["1", "2"]


def test_form_adds_two_tunings_and_delete_removes_only_one(
    client: TestClient, settings: Settings, db_session: Session, score_set: ScoreSet, editor: User
) -> None:
    """The delete form with a tuning removes only that line, without it every line goes."""
    clarinet = instrument_named(db_session, "Klarinette")
    log_in(client, editor, settings)
    url = f"{BASE}/{score_set.id}/lineup"

    client.post(url, data={"instrument_id": str(clarinet.id), "tuning": "B", "parts": "1, 2, Solo"})
    client.post(url, data={"instrument_id": str(clarinet.id), "tuning": "Es", "parts": "2"})
    db_session.refresh(score_set)
    assert {(e.tuning, tuple(e.parts)) for e in score_set.lineup} == {
        ("B", ("1", "2", "Solo")),
        ("Es", ("1", "2")),
    }

    client.post(f"{url}/{clarinet.id}/delete", data={"tuning": "Es"})
    db_session.refresh(score_set)
    assert [e.tuning for e in score_set.lineup] == ["B"]

    client.post(url, data={"instrument_id": str(clarinet.id), "tuning": "Es"})
    client.post(f"{url}/{clarinet.id}/delete")
    db_session.refresh(score_set)
    assert score_set.lineup == []


def test_api_lineup_accepts_tuning_parts_and_legacy_count(
    client: TestClient,
    app: FastAPI,
    settings: Settings,
    db_session: Session,
    score_set: ScoreSet,
    editor: User,
) -> None:
    """The API takes `parts` and `tuning` and still the old `part_count`."""
    idp = FakeIdp()
    use_fake_idp(app, settings, idp)
    headers = bearer(idp.token(sub=editor.oidc_subject, email=editor.email))
    url = f"/api/v1/g/beispiel/scores/{score_set.id}/lineup"
    clarinet = str(instrument_named(db_session, "Klarinette").id)
    add_file(db_session, score_set, "Klarinette", "1+2", "B")

    new = client.put(
        url,
        json={
            "lines": [
                {"instrument_id": clarinet, "tuning": "B", "parts": ["1", "2", "Solo"]},
                {"instrument_id": clarinet, "tuning": "Es", "part_count": 2},
            ]
        },
        headers=headers,
    )

    lines = {line["tuning"]: line for line in new.json()["lineup"]}
    assert new.status_code == 200
    assert lines["B"]["parts"] == ["1", "2", "Solo"]
    assert lines["B"]["part_count"] == 3
    assert lines["B"]["missing_parts"] == ["Solo"]
    assert lines["B"]["missing"] == []
    assert lines["Es"]["parts"] == ["1", "2"]
    assert lines["Es"]["missing"] == [1, 2]

    twice = client.put(
        url,
        json={"lines": [{"instrument_id": clarinet, "tuning": "B"}] * 2},
        headers=headers,
    )
    assert twice.status_code == 422


def test_delete_with_dash_removes_only_the_line_without_tuning(
    client: TestClient, settings: Settings, db_session: Session, score_set: ScoreSet, editor: User
) -> None:
    """Field "-" means the line without tuning, a tuning its own line, no field every line."""
    clarinet = instrument_named(db_session, "Klarinette")
    log_in(client, editor, settings)
    url = f"{BASE}/{score_set.id}/lineup"

    def fill() -> None:
        set_lineup(
            db_session,
            score_set,
            [LineupInput(clarinet.id), LineupInput(clarinet.id, "B", ("1", "2"))],
        )

    fill()
    client.post(f"{url}/{clarinet.id}/delete", data={"tuning": "-"})
    db_session.refresh(score_set)
    assert [e.tuning for e in score_set.lineup] == ["B"]

    fill()
    client.post(f"{url}/{clarinet.id}/delete", data={"tuning": "B"})
    db_session.refresh(score_set)
    assert [e.tuning for e in score_set.lineup] == [None]

    fill()
    client.post(f"{url}/{clarinet.id}/delete")
    db_session.refresh(score_set)
    assert score_set.lineup == []


def test_lineup_from_files_keeps_huge_numbers_as_words(
    db_session: Session, score_set: ScoreSet
) -> None:
    """A part like "99999999999999999999" does not turn into a range of that many parts."""
    add_file(db_session, score_set, "Klarinette", "99999999999999999999", "B")
    add_file(db_session, score_set, "Klarinette", "²", "B")

    lines = lineup_from_files(score_set)

    assert len(lines) == 1
    assert set(lines[0].parts) == {"99999999999999999999", "²"}


def test_lineup_from_files_caps_numbered_parts_at_99(
    db_session: Session, score_set: ScoreSet
) -> None:
    """A part 99 gives 99 numbered parts, a part 100 is kept as a word."""
    add_file(db_session, score_set, "Klarinette", "99", "B")
    add_file(db_session, score_set, "Klarinette", "100", "B")

    parts = lineup_from_files(score_set)[0].parts

    assert parts[:99] == [str(n) for n in range(1, 100)]
    assert parts[99:] == ["100"]


# --- parts overview (#731) ------------------------------------------------------------------------


def own(db: Session, name: str, tuning: str | None = "B") -> SimpleNamespace:
    """Builds a member's instrument as ``OwnPart`` compares it.

    :param db: Database session.
    :param name: Instrument name.
    :param tuning: Tuning of the member's instrument.
    :return: Object with ``instrument_id``, ``tuning`` and ``part``.
    """
    return SimpleNamespace(instrument_id=instrument_named(db, name).id, tuning=tuning, part=None)


def test_overview_groups_files_by_lineup_line_and_opens_incomplete(
    db_session: Session, score_set: ScoreSet
) -> None:
    lineup(db_session, score_set, ("Klarinette", 2), ("Trompete", 2))
    add_file(db_session, score_set, "Klarinette", 1, "B")
    add_file(db_session, score_set, "Klarinette", 2, "B")
    add_file(db_session, score_set, "Trompete", 1, "B")

    result = parts_overview(score_set, score_set.files, [])

    assert result.has_lineup and not result.complete
    assert [(g.title, len(g.files), g.open) for g in result.groups] == [
        ("Klarinette in B", 2, False),
        ("Trompete in B", 1, True),
    ]
    assert result.groups[1].gap is not None and result.groups[1].gap.missing == ["2"]


def test_overview_counts_a_complete_lineup(db_session: Session, score_set: ScoreSet) -> None:
    lineup(db_session, score_set, ("Klarinette", 3), ("Trompete", 1))
    for number in (1, 2, 3):
        add_file(db_session, score_set, "Klarinette", number, "B")
    add_file(db_session, score_set, "Trompete", None, "B")

    result = parts_overview(score_set, score_set.files, [own(db_session, "Trompete")])

    assert result.complete
    assert (result.instrument_count, result.part_count) == (2, 4)
    # Complete groups stay closed, only the member's own instrument is open
    assert [(g.title, g.open, g.is_own) for g in result.groups] == [
        ("Klarinette in B", False, False),
        ("Trompete in B", True, True),
    ]


def test_overview_puts_files_without_a_line_under_sonstiges(
    db_session: Session, score_set: ScoreSet
) -> None:
    lineup(db_session, score_set, ("Trompete", 1))
    add_file(db_session, score_set, "Trompete", None, "B")
    tuba = add_file(db_session, score_set, "Tuba", None, "B")

    result = parts_overview(score_set, score_set.files, [])

    assert [g.title for g in result.groups] == ["Trompete in B", "Sonstiges"]
    assert result.groups[1].gap is None and result.groups[1].files == [tuba]


def test_overview_without_lineup_groups_by_instrument_and_tuning(
    db_session: Session, score_set: ScoreSet
) -> None:
    add_file(db_session, score_set, "Trompete", 1, "B")
    add_file(db_session, score_set, "Trompete", 2, "B")
    add_file(db_session, score_set, "Trompete", 1, "C")

    result = parts_overview(score_set, score_set.files, [])

    assert not result.has_lineup and not result.complete
    assert [(g.title, len(g.files)) for g in result.groups] == [
        ("Trompete in C", 1),
        ("Trompete in B", 2),
    ]
    assert all(g.gap is None and g.open for g in result.groups)


def test_overview_keeps_every_file_in_exactly_one_group(
    db_session: Session, score_set: ScoreSet
) -> None:
    set_lineup(
        db_session,
        score_set,
        [
            LineupInput(instrument_named(db_session, "Klarinette").id, "B", ()),
            LineupInput(instrument_named(db_session, "Klarinette").id, "Es", ()),
        ],
    )
    add_file(db_session, score_set, "Klarinette", None, None)

    result = parts_overview(score_set, score_set.files, [])

    assert sum(len(g.files) for g in result.groups) == 1


def test_overview_only_own_keeps_own_groups_even_without_files(
    db_session: Session, score_set: ScoreSet
) -> None:
    lineup(db_session, score_set, ("Klarinette", 1), ("Trompete", 2), ("Tuba", 1))
    add_file(db_session, score_set, "Klarinette", None, "B")
    mine = [own(db_session, "Trompete")]

    result = parts_overview(score_set, [], mine, only_own=True)

    assert [g.title for g in result.groups] == ["Trompete in B"]
    assert result.groups[0].files == [] and result.groups[0].open


def test_page_shows_summary_and_closed_groups_for_a_complete_lineup(
    client: TestClient, settings: Settings, db_session: Session, score_set: ScoreSet, editor: User
) -> None:
    lineup(db_session, score_set, ("Trompete", 1))
    add_file(db_session, score_set, "Trompete", None, "B")
    log_in(client, editor, settings)

    page = client.get(f"{BASE}/{score_set.id}").text

    assert "Stimmen und Besetzung" in page
    assert "Vollständig" in page and "1 Instrument · 1 Stimme" in " ".join(page.split())
    assert 'class="nw-parts-group" open' not in page
    assert f'id="file-{score_set.files[0].id}"' in page


def test_page_opens_incomplete_groups_and_lists_sonstiges(
    client: TestClient, settings: Settings, db_session: Session, score_set: ScoreSet, editor: User
) -> None:
    lineup(db_session, score_set, ("Trompete", 2))
    add_file(db_session, score_set, "Trompete", 1, "B")
    add_file(db_session, score_set, "Tuba", None, "B")
    log_in(client, editor, settings)

    page = client.get(f"{BASE}/{score_set.id}").text

    assert page.count('class="nw-parts-group" open') == 1
    assert "Stimme 2 fehlt" in page and "Sonstiges" in page
    # The forms are modals opened by two buttons in one row (#760)
    assert "Stimme hochladen" in page and "Instrument hinzufügen" in page
    assert 'data-bs-target="#upload-modal"' in page and 'id="upload-modal"' in page
    assert 'data-bs-target="#lineup-modal"' in page and 'id="lineup-modal"' in page
    assert "nw-file-edit" not in page


def test_overview_names_the_group_that_shows_a_file_covering_another_line(
    db_session: Session, score_set: ScoreSet
) -> None:
    set_lineup(
        db_session,
        score_set,
        [
            LineupInput(instrument_named(db_session, "Klarinette").id, "B", ()),
            LineupInput(instrument_named(db_session, "Klarinette").id, "Es", ()),
        ],
    )
    add_file(db_session, score_set, "Klarinette", None, None)

    result = parts_overview(score_set, score_set.files, [])

    shown = [g for g in result.groups if g.files]
    empty = [g for g in result.groups if not g.files]
    shown_group = shown[0]
    assert len(empty) == 1 and empty[0].gap is not None and empty[0].gap.complete
    assert empty[0].covered_by == [(shown_group.title, shown_group.anchor)]
    assert shown_group.covered_by == []


def test_page_shows_covered_by_instead_of_no_file(
    client: TestClient, settings: Settings, db_session: Session, score_set: ScoreSet, editor: User
) -> None:
    set_lineup(
        db_session,
        score_set,
        [
            LineupInput(instrument_named(db_session, "Klarinette").id, "B", ()),
            LineupInput(instrument_named(db_session, "Klarinette").id, "Es", ()),
        ],
    )
    add_file(db_session, score_set, "Klarinette", None, None)
    log_in(client, editor, settings)

    page = client.get(f"{BASE}/{score_set.id}").text

    assert "Abgedeckt durch:" in page
    assert "Noch keine Datei für diese Zeile." not in page


def test_open_parameter_unfolds_the_group_of_that_file(
    client: TestClient, settings: Settings, db_session: Session, score_set: ScoreSet, editor: User
) -> None:
    lineup(db_session, score_set, ("Trompete", 1))
    score_file = add_file(db_session, score_set, "Trompete", None, "B")
    log_in(client, editor, settings)

    closed = client.get(f"{BASE}/{score_set.id}?voices=all").text
    opened = client.get(f"{BASE}/{score_set.id}?voices=all&open={score_file.id}").text

    assert 'class="nw-parts-group" open' not in closed
    assert 'class="nw-parts-group" open' in opened


def test_status_hint_is_only_for_editors(
    client: TestClient, settings: Settings, db_session: Session, score_set: ScoreSet, group: Group
) -> None:
    lineup(db_session, score_set, ("Trompete", 2))
    add_file(db_session, score_set, "Trompete", 1, "B")
    member = make_user(db_session, "Mia")
    add_member(db_session, group, member, Role.MEMBER)
    log_in(client, member, settings)

    page = client.get(f"{BASE}/{score_set.id}?voices=all").text

    assert "Der Status wird aus der Besetzung berechnet" not in page
