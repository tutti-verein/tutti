# SPDX-License-Identifier: AGPL-3.0-or-later
"""Rules of the printed parts musicians still need (#1467), without pages.

Which part a member gets without saying, whom a typed name means, what is refused, how a request
moves, what is purged, exported, imported, disclosed and erased, and two forms sent at once.
"""

import uuid
import zipfile
from datetime import timedelta
from pathlib import Path

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from tests.factories import add_member, make_group, make_score_set, make_user
from tests.part_request_helpers import Band, ask, make_band, stored
from tests.race_helpers import race
from tests.test_races import factory  # noqa: F401 - fixture with sessions that really commit
from tests.test_score_files import instrument_named
from tutti.config import Settings
from tutti.disclosure import Subject
from tutti.groups.account_export import _group_data
from tutti.models import (
    Group,
    MemberInstrument,
    Membership,
    ObjectEvent,
    PartRequest,
    PartRequestReason,
    PartRequestStatus,
    Piece,
)
from tutti.models.base import utc_now
from tutti.modules.noten.catalog.service import delete_score_set
from tutti.modules.noten.export_tables import noten_tables
from tutti.modules.noten.part_requests import privacy, service
from tutti.modules.noten.part_requests.service import (
    PartRequestError,
    PartRequestFilter,
    PartRequestSort,
    Wanted,
)
from tutti.modules.noten.transfer import _import_part_requests

READY, OPEN = PartRequestStatus.READY, PartRequestStatus.OPEN
HANDED_OVER, DECLINED = PartRequestStatus.HANDED_OVER, PartRequestStatus.DECLINED


@pytest.fixture
def band(db_session: Session, settings: Settings) -> Band:
    """Creates the group of the tests.

    :param db_session: Database session of the test.
    :param settings: Settings holding the data directory.
    :return: The group with its people.
    """
    return make_band(db_session, settings)


def test_a_member_gets_the_part_of_the_profile(db_session: Session, band: Band) -> None:
    """Without a part the first instrument with a PDF counts, else the first one."""
    horn = instrument_named(db_session, "Horn")
    db_session.add(MemberInstrument(membership_id=band.theo.id, instrument_id=horn.id, tuning="F"))
    db_session.commit()
    db_session.expire_all()

    march, polka, free = ask(db_session, band, band.march, band.polka, "Neuer Marsch")

    first = service.own_parts(band.theo)[0]
    assert march.instrument_id == first.instrument_id == free.instrument_id
    pages = 4 if first.instrument.name == "Horn" else 2
    assert [each.page_count for each in service.matching_files(march)] == [pages]
    assert polka.instrument.name == "Horn"
    assert [each.page_count for each in service.matching_files(polka)] == [3]
    assert free.score_set is None and free.instrument is not None
    assert service.matching_files(free) == []


def test_the_instrument_of_the_profile_completes_a_typed_part(
    db_session: Session, band: Band
) -> None:
    """A number without an instrument would name no part and find no PDF."""
    horn = instrument_named(db_session, "Horn")
    db_session.add(MemberInstrument(membership_id=band.theo.id, instrument_id=horn.id, tuning="F"))
    db_session.commit()
    db_session.expire_all()

    first, other = ask(
        db_session, band, Wanted(band.march, "", None, "B", "1"), Wanted(band.march, "", None, "F")
    )

    assert first.part_label == "Trompete in B 1"
    assert [each.page_count for each in service.matching_files(first)] == [1]
    assert other.part_label == "Horn in F"


def test_a_named_part_wins_over_the_profile(db_session: Session, band: Band) -> None:
    """The Notenwart may note another part than the one of the profile."""
    trumpet = instrument_named(db_session, "Trompete")
    (made,) = ask(db_session, band, Wanted(band.march, "", trumpet.id, "b", "1"))

    assert (made.tuning, made.part) == ("B", "1")
    assert [each.page_count for each in service.matching_files(made)] == [1]


def test_a_typed_name_means_exactly_one_member(db_session: Session, band: Band) -> None:
    """A name two members have stays a text, as does one nobody has."""
    assert service.person_of(db_session, band.group, "  theo   trompeter ").membership == band.theo
    assert service.person_of(db_session, band.group, "Aushilfe Anna").membership is None
    add_member(db_session, band.group, make_user(db_session, "Theo Trompeter"))
    assert service.person_of(db_session, band.group, "Theo Trompeter").membership is None

    (made,) = ask(db_session, band, band.march, of="Aushilfe Anna")
    assert (made.name, made.membership_id, made.instrument_id) == ("Aushilfe Anna", None, None)


def test_the_same_part_twice_in_one_form_stores_none(db_session: Session, band: Band) -> None:
    """All parts of a form are stored or none, also when the second one repeats the first."""
    with pytest.raises(PartRequestError) as refused:
        ask(db_session, band, band.polka, band.march, band.march)
    db_session.rollback()

    assert refused.value.api_code == "already_exists" and "Marsch" in str(refused.value)
    assert service.list_requests(db_session, band.group, which=PartRequestFilter.ALL)[1] == 0


@pytest.mark.parametrize(
    ("wanted", "field", "code"),
    [
        ([], "items", ""),
        ([Wanted(None, "  ")], "items.0.title", ""),
        ([Wanted(None, "x" * 301)], "items.0.title", ""),
        ([Wanted(None, "Marsch", uuid.uuid4())], "items.0.instrument_id", ""),
        ([Wanted(None, "Neu")] * (service.MAX_WANTED + 1), "items", ""),
    ],
    ids=["none", "no title", "long title", "unknown instrument", "too many"],
)
def test_refusals_store_nothing(
    db_session: Session, band: Band, wanted: list[Wanted], field: str | None, code: str
) -> None:
    """A refused form stores none of its parts and names the field."""
    with pytest.raises(PartRequestError) as refused:
        ask(db_session, band, *wanted)
    db_session.rollback()

    assert refused.value.field == field
    if code:
        assert refused.value.api_code == code
    assert stored(db_session) == []


def test_the_same_part_is_waited_for_once(db_session: Session, band: Band) -> None:
    """A member waits for a part once; after it was handed over it may get lost again."""
    (first,) = ask(db_session, band, band.march)
    with pytest.raises(PartRequestError) as refused:
        ask(db_session, band, band.march)
    db_session.rollback()
    assert refused.value.api_code == "already_exists" and "Marsch" in str(refused.value)

    service.set_status(db_session, band.group, [first.id], HANDED_OVER)
    ask(db_session, band, band.march)
    with pytest.raises(PartRequestError) as refused:
        service.set_status(db_session, band.group, [first.id], OPEN)
    db_session.rollback()
    assert refused.value.api_code == "already_exists"


def test_only_so_many_requests_wait_per_member(
    db_session: Session, band: Band, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The limit counts what is open or ready, not what is done."""
    monkeypatch.setattr(service, "MAX_PENDING", 2)
    first, _second = ask(db_session, band, "Eins", "Zwei")
    with pytest.raises(PartRequestError) as refused:
        ask(db_session, band, "Drei")
    db_session.rollback()
    assert refused.value.api_code == "limit_reached"

    service.set_status(db_session, band.group, [first.id], HANDED_OVER)
    assert ask(db_session, band, "Drei")


def test_states_carry_a_word_and_a_day(db_session: Session, band: Band) -> None:
    """Declining needs a reason, a later state drops the word, the day follows the state."""
    (made,) = ask(db_session, band, band.march)
    entered = made.status_at
    with pytest.raises(PartRequestError) as refused:
        service.set_status(db_session, band.group, [made.id], DECLINED, " ")
    assert refused.value.field == "answer"

    service.set_status(db_session, band.group, [made.id], READY, "Im Schrank")
    assert (made.answer, made.status_at > entered) == ("Im Schrank", True)
    ready = made.status_at
    service.set_status(db_session, band.group, [made.id], READY, "Im Probelokal")
    assert (made.answer, made.status_at) == ("Im Probelokal", ready)
    service.set_status(db_session, band.group, [made.id], HANDED_OVER)
    assert made.answer is None


def test_a_member_takes_back_only_what_is_open_and_theirs(db_session: Session, band: Band) -> None:
    """Somebody else's request does not exist for a member."""
    made, ready = ask(db_session, band, band.march, "Alt")
    service.set_status(db_session, band.group, [ready.id], READY)
    with pytest.raises(LookupError):
        service.withdraw(db_session, band.nora, made.id)
    with pytest.raises(PartRequestError) as refused:
        service.withdraw(db_session, band.theo, ready.id)
    assert refused.value.api_code == "closed"
    service.withdraw(db_session, band.theo, made.id)
    assert stored(db_session) == [("Theo Trompeter", "Alt", "ready")]


def test_the_list_filters_and_sorts(db_session: Session, band: Band) -> None:
    """By person or by piece, by status and by text; a renamed piece shows its new name."""
    march, old = ask(db_session, band, band.march, "Alter Walzer")
    ask(db_session, band, band.march, band.polka, of="Aushilfe Anna")
    service.set_status(db_session, band.group, [old.id], DECLINED, "Vergriffen")
    db_session.get_one(Piece, band.march.piece_id).title = "Zapfenstreich"
    db_session.commit()

    def titles(**filters: object) -> list[tuple[str, str]]:
        """Lists person and piece of the matching requests.

        :param filters: Arguments of ``list_requests``.
        :return: The rows in order.
        """
        found, total = service.list_requests(db_session, band.group, **filters)
        assert total == len(found)
        return [(each.name.split()[0], each.piece_title) for each in found]

    assert titles() == [
        ("Aushilfe", "Polka"),
        ("Aushilfe", "Zapfenstreich"),
        ("Theo", "Zapfenstreich"),
    ]
    assert titles(sort=PartRequestSort.PIECE)[0] == ("Aushilfe", "Polka")
    assert titles(which=PartRequestFilter.DECLINED) == [("Theo", "Alter Walzer")]
    assert len(titles(which=PartRequestFilter.ALL)) == 4
    assert titles(q="zapfen", membership_id=band.theo.id) == [("Theo", "Zapfenstreich")]
    assert titles(q="100%") == [] and len(titles(q="theo")) == 1
    assert len(titles(score_set_id=band.polka.id)) == 1
    assert service.pending_sets(db_session, band.theo, [band.march.id, band.polka.id]) == {
        band.march.id
    }
    assert march.piece_title == "Zapfenstreich"


def test_a_deleted_score_set_leaves_its_title(db_session: Session, band: Band) -> None:
    """The request stays with the last title and has nothing to print."""
    (made,) = ask(db_session, band, band.march)
    db_session.get_one(Piece, band.march.piece_id).title = "Zapfenstreich"
    db_session.commit()
    delete_score_set(db_session, band.march)
    db_session.commit()
    db_session.expire_all()

    assert (made.score_set_id, made.piece_title) == (None, "Zapfenstreich")
    assert service.matching_files(made) == []


def test_leaving_takes_the_requests_along(db_session: Session, band: Band) -> None:
    """A request hangs on the membership; one for a typed name stays."""
    ask(db_session, band, band.march)
    ask(db_session, band, band.march, of="Aushilfe Anna")
    db_session.delete(db_session.get_one(Membership, band.theo.id))
    db_session.commit()
    assert stored(db_session) == [("Aushilfe Anna", "Marsch", "open")]


def test_finished_requests_go_after_a_year(db_session: Session, band: Band) -> None:
    """Handed over and declined requests are deleted, however old an open one stays."""
    rows = ask(db_session, band, "Offen", "Bereit", "Übergeben", "Abgelehnt", "Frisch")
    for row, status in zip(rows, (OPEN, READY, HANDED_OVER, DECLINED, HANDED_OVER), strict=True):
        row.status = status
        row.status_at = utc_now() - service.KEEP - timedelta(days=1)
    rows[-1].status_at = utc_now()
    db_session.commit()

    assert service.purge_finished(db_session) == 2
    assert {title for _name, title, _status in stored(db_session)} == {"Offen", "Bereit", "Frisch"}


def test_the_change_log_names_the_piece_but_nobody(db_session: Session, band: Band) -> None:
    """Who needs a part and what was said about it stay out of the log."""
    (made,) = ask(db_session, band, band.march, note="Hund hat sie gefressen")
    service.set_status(db_session, band.group, [made.id], READY, "Bei Erika")
    db_session.commit()

    text = " ".join(
        str({name: value for name, value in vars(row).items() if name != "_sa_instance_state"})
        for row in db_session.scalars(select(ObjectEvent).where(ObjectEvent.object_id == made.id))
    )
    assert "Marsch" in text
    assert not [each for each in ("Theo", "Hund", "Erika") if each in text]


def test_exports_have_the_requests_and_an_import_reads_them(
    db_session: Session, settings: Settings, band: Band, tmp_path: Path
) -> None:
    """Table export and account export; the import keeps names and skips broken entries."""
    (made,) = ask(db_session, band, band.march, note="Bitte bald")
    ask(db_session, band, "Freier Titel", of="Aushilfe Anna")
    service.set_status(db_session, band.group, [made.id], READY, "Im Schrank")
    db_session.commit()

    table = {each.name: each for each in noten_tables(db_session, band.group).tables}
    rows = table["part_requests"].rows
    assert {(row["person_name"], row["title"]) for row in rows} == {
        ("Theo Trompeter", "Marsch"),
        ("Aushilfe Anna", "Freier Titel"),
    }

    with zipfile.ZipFile(tmp_path / "x.zip", "w") as archive:
        data = _group_data(db_session, settings, band.group, archive, "g")["part_requests"]
    other = make_group(db_session, "ziel", "Musterhausen")
    march = make_score_set(db_session, other, "Marsch")
    broken = [None, {}, {**data[0], "person": " "}, {**data[0], "status": "weg"}, "x"]
    instruments = {"Trompete": instrument_named(db_session, "Trompete")}
    sets = {str(band.march.id): march.id}
    _import_part_requests(db_session, other, [*data, *broken], sets, instruments)
    _import_part_requests(db_session, other, None, sets, instruments)
    db_session.commit()

    found, _total = service.list_requests(db_session, other)
    assert [(each.name, each.piece_title, each.membership_id) for each in found] == [
        ("Aushilfe Anna", "Freier Titel", None),
        ("Theo Trompeter", "Marsch", None),
    ]
    theo = found[1]
    assert (theo.score_set_id, theo.part_label) == (march.id, "Trompete in B 2")
    assert (theo.status, theo.answer, theo.note) == (READY, "Im Schrank", "Bitte bald")
    assert (theo.created_at, theo.status_at) == (made.created_at, made.status_at)


def test_disclosure_and_erasure_know_the_requests(db_session: Session, band: Band) -> None:
    """The requests of the login are named and deleted, those of a namesake only pointed out."""
    ask(db_session, band, band.march)
    ask(db_session, band, "Polka", of="Aushilfe Anna")

    def seen_as(user_id: uuid.UUID | None, name: str, allowed: bool = True) -> Subject:
        """Describes a person of the card index.

        :param user_id: Their login.
        :param name: Their name.
        :param allowed: Whether the one who asks has every right.
        :return: The subject.
        """
        return Subject(band.group, uuid.uuid4(), user_id, name, None, lambda _right: allowed)

    theo = seen_as(band.theo.user_id, "Theo Trompeter")
    anna = seen_as(None, "aushilfe anna")
    for who, counts, title in ((theo, [1, 0], "Marsch"), (anna, [0, 1], "Polka")):
        found = privacy._find(db_session, who)
        assert [each.count for each in found] == counts
        assert [each.details for each in found if each.count] == [(title,)]
        (section,) = privacy.disclosure(db_session, who).sections
        assert len(section.rows) == 1
        privacy._clear(db_session, who, ())
    db_session.commit()
    assert stored(db_session) == [("Aushilfe Anna", "Polka", "open")]

    without = privacy.disclosure(db_session, seen_as(None, "Aushilfe Anna", allowed=False))
    assert without.missing and not without.sections


def test_two_forms_at_once_ask_only_once(
    factory: sessionmaker,  # noqa: F811
    settings: Settings,
) -> None:
    """The second form waits for the first one and is told that the part is asked for."""
    with factory() as db:
        band = make_band(db, settings)
        theo, group, march = band.theo.id, band.group.id, band.march.id

    def form(db: Session) -> list[PartRequest]:
        """Asks for the march as a request of its own does.

        :param db: Session of the request.
        :return: The new requests.
        """
        membership = db.get_one(Membership, theo)
        home = db.get_one(Group, group)
        wanted = [Wanted(service.score_set_of(db, home, march), "")]
        person = service.member_person(membership)
        return service.create(db, home, membership.user, person, wanted, PartRequestReason.LOST)

    _first, second = race(factory, form, form)

    assert isinstance(second, PartRequestError) and second.api_code == "already_exists"
    with factory() as db:
        assert len(db.scalars(select(PartRequest)).all()) == 1
