# SPDX-License-Identifier: AGPL-3.0-or-later
"""Two people at the letters of the committee at the same moment (#1433).

One request lets another one in before it commits (``race_helpers.race``). Nobody's change may get
lost without a word, and a draft that becomes a sent letter keeps the protection of one. Groups,
clubs and people are invented.
"""

import uuid
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

from sqlalchemy.orm import Session, sessionmaker
from starlette.requests import Request

from tests.race_helpers import race
from tests.test_races import context, factory, make_club  # noqa: F401 - fixture
from tutti.address_book.api import AddressPatch, update_address_api
from tutti.address_book.service import AddressValues, create_address
from tutti.clock import today
from tutti.config import Settings
from tutti.models import Address, CommitteeLetter, Group
from tutti.modules.ausschuss.letter_routes import RecipientForm, add_recipient
from tutti.modules.ausschuss.letters import (
    LetterValues,
    SentLetterKept,
    create_letter,
    delete_letter,
    mark_sent,
    recipients,
    update_letter,
    values_from,
)
from tutti.modules.ausschuss.letters_api import CommitteeLetterPatch, update_letter_api


def make_draft(db: Session) -> tuple[uuid.UUID, uuid.UUID, uuid.UUID]:
    """Creates the group with a secretary and a draft.

    :param db: Database session, committed at the end.
    :return: Ids of the group, the secretary and the draft.
    """
    group, iris = make_club(db, "ausschuss")
    letter = create_letter(
        db, group, iris, LetterValues("Einladung", today(), body="Wir laden euch ein.")
    )
    db.commit()
    return group.id, iris.id, letter.id


def web_request(settings: Settings) -> Request:
    """Makes a request a route can put its toast into.

    :param settings: Settings of the app.
    :return: The request.
    """
    app = SimpleNamespace(state=SimpleNamespace(settings=settings))
    return Request({"type": "http", "headers": [], "session": {}, "app": app, "path": "/"})


def test_two_recipients_added_at_once_both_stay(
    factory: sessionmaker,  # noqa: F811
    settings: Settings,
) -> None:
    with factory() as db:
        _group_id, user_id, letter_id = make_draft(db)

    def add(name: str) -> Any:
        """Prepares the request that adds one club."""

        def run(db: Session) -> Any:
            """Loads the letter as the route does and adds the club."""
            letter = db.get_one(CommitteeLetter, letter_id)
            ctx = context(db, user_id)
            # The route commits at its end, here ``race`` does it once the other one waits
            with patch.object(db, "commit", db.flush):
                return add_recipient(
                    web_request(settings), ctx, db, letter, RecipientForm(name=name)
                )

        return run

    _first, second = race(factory, add("Brassband Musterhausen"), add("Trachtenverein"))

    assert not isinstance(second, Exception), second
    with factory() as db:
        rows = recipients(db, db.get_one(CommitteeLetter, letter_id))
        assert [row.name for row in rows] == ["Brassband Musterhausen", "Trachtenverein"]


def test_patch_keeps_the_field_somebody_else_saved_just_now(
    factory: sessionmaker,  # noqa: F811
) -> None:
    with factory() as db:
        group_id, user_id, letter_id = make_draft(db)

    def text(db: Session) -> None:
        """Writes a new text."""
        letter = db.get_one(CommitteeLetter, letter_id)
        values = values_from(letter)
        changed = LetterValues(values.subject, values.written_on, body="Neuer Text.")
        update_letter(db, db.get_one(Group, group_id), letter, changed)

    def subject(db: Session) -> Any:
        """Changes the subject only."""
        letter = db.get_one(CommitteeLetter, letter_id)
        body = CommitteeLetterPatch(subject="Einladung zum Fest")
        return update_letter_api(body, context(db, user_id), db, letter)

    _first, second = race(factory, text, subject)

    assert not isinstance(second, Exception), second
    with factory() as db:
        letter = db.get_one(CommitteeLetter, letter_id)
        assert (letter.subject, letter.body) == ("Einladung zum Fest", "Neuer Text.")


def test_patch_of_an_address_keeps_the_field_saved_just_now(
    factory: sessionmaker,  # noqa: F811
) -> None:
    with factory() as db:
        group, iris = make_club(db, "ausschuss")
        user_id = iris.id
        address_id = create_address(db, group, AddressValues("Brassband Musterhausen")).id
        db.commit()

    def change(**sent: str) -> Any:
        """Prepares the request that changes some fields."""

        def run(db: Session) -> Any:
            """Loads the entry as the route does and changes it."""
            address = db.get_one(Address, address_id)
            ctx = context(db, user_id)
            with patch.object(db, "commit", db.flush):
                return update_address_api(AddressPatch(**sent), ctx, db, address)

        return run

    _first, second = race(
        factory, change(email="vorstand@example.org"), change(contact_person="Erika Muster")
    )

    assert not isinstance(second, Exception), second
    with factory() as db:
        address = db.get_one(Address, address_id)
        assert (address.email, address.contact_person) == ("vorstand@example.org", "Erika Muster")


def test_letter_sent_at_the_same_moment_is_not_deleted_as_a_draft(
    factory: sessionmaker,  # noqa: F811
    settings: Settings,
) -> None:
    with factory() as db:
        group_id, _user_id, letter_id = make_draft(db)

    def send(db: Session) -> None:
        """Marks the draft as sent."""
        letter = db.get_one(CommitteeLetter, letter_id)
        mark_sent(db, settings, db.get_one(Group, group_id), letter, check_quota=False)

    def delete(db: Session) -> None:
        """Deletes the draft, without the right to delete a sent letter."""
        letter = db.get_one(CommitteeLetter, letter_id)
        delete_letter(db, settings, letter, may_delete_sent=False)

    _first, second = race(factory, send, delete)

    assert isinstance(second, SentLetterKept)
    with factory() as db:
        assert db.get_one(CommitteeLetter, letter_id).sent_on is not None
