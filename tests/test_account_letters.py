# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the letters of the committee in the account export and import (#1433).

``tests/test_account_ausschuss.py`` compares every table of the demo committee before and after a
move. Here are the parts a comparison without keys does not show: the PDF and the pages of each
recipient, the links to address book and project, and what a broken archive leaves behind.
"""

import json
import zipfile
from collections.abc import Callable
from datetime import date
from pathlib import Path
from typing import Any

import pymupdf
import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.factories import make_group, make_project, make_user
from tests.test_account_inventory import new_groups
from tests.test_accounts import exported_archive, second_account
from tutti.address_book.service import AddressValues, create_address
from tutti.config import Settings
from tutti.groups.account_import import import_archive
from tutti.models import (
    Account,
    Address,
    CommitteeLetter,
    CommitteeLetterRecipient,
    CommitteeLetterTemplate,
    CommitteeSettings,
    Group,
    PlanningProject,
)
from tutti.modules import MODULES
from tutti.modules.ausschuss.letter_setup import (
    LetterSettings,
    TemplateValues,
    create_letter_template,
    store_letter_settings,
)
from tutti.modules.ausschuss.letters import (
    LetterValues,
    RecipientValues,
    copy_letter,
    create_letter,
    letter_pdf,
    mark_sent,
    recipients,
)

type World = tuple[Account, Group]


@pytest.fixture
def world(db_session: Session, settings: Settings) -> World:
    """An account whose group has a sent letter to two clubs and a draft for a project.

    :param db_session: Database session of the test.
    :param settings: Settings with the file store.
    :return: The account and the group.
    """
    owner = make_user(db_session, "Besitzerin")
    account = second_account(db_session, owner, "Stadtkapelle Beispielstadt")
    group = make_group(db_session, "beispielstadt", "Stadtkapelle Beispielstadt", account)
    group.enabled_modules = [module.key for module in MODULES]
    project = make_project(db_session, group, "Sommerfest")
    store_letter_settings(db_session, group, LetterSettings("Stadtkapelle, Musikweg 2", "Fuß"))
    entry = create_address(
        db_session,
        group,
        AddressValues("Brassband Musterhausen", address="Probenweg 4\n12346 Musterhausen"),
    )
    create_letter_template(db_session, group, TemplateValues("Einladung", body="Hallo {verein}"))
    day = date(2027, 5, 1)
    # Each letter runs over three pages, so those of the second recipient start at the fourth
    sent = create_letter(
        db_session,
        group,
        owner,
        LetterValues("Einladung", day, body="für {verein}\n\n" + "Zeile\n\n" * 60),
        addressed=[
            RecipientValues(address_id=entry.id),
            RecipientValues(contact=AddressValues("Trachtenverein Musterhausen")),
        ],
    )
    mark_sent(db_session, settings, group, sent)
    create_letter(
        db_session,
        group,
        owner,
        LetterValues("Entwurf", day, body="Text", project_id=project.id),
        addressed=[RecipientValues(address_id=entry.id)],
        may_link_project=True,
    )
    db_session.commit()
    return account, group


def moved(
    db: Session,
    settings: Settings,
    account: Account,
    tmp_path: Path,
    change: Callable[[dict[str, Any], dict[str, bytes]], None] | None = None,
    entries: tuple[dict[str, Any], ...] = (),
) -> tuple[Group, list[str]]:
    """Exports the account and imports it again.

    :param db: Database session of the test.
    :param settings: Settings with the file store.
    :param account: The account.
    :param tmp_path: Folder for a changed archive.
    :param change: Gets the committee's part and the files by path and changes them in place.
    :param entries: Entries added to the address book of the archive, which is part of the group.
    :return: The new group and the notes of the import.
    """
    archive = exported_archive(db, settings, account)
    if change is not None:
        with zipfile.ZipFile(archive) as opened:
            files = {name: opened.read(name) for name in opened.namelist()}
        document = json.loads(files["export.json"])
        own = next(each for each in document["groups"] if each["slug"] == "beispielstadt")
        change(own["modules"]["ausschuss"], files)
        own["addresses"] += entries
        files["export.json"] = json.dumps(document).encode()
        archive = tmp_path / "changed.zip"
        with zipfile.ZipFile(archive, "w") as written:
            for name, content in files.items():
                written.writestr(name, content)
    new_account, notes = import_archive(db, settings, archive, [make_user(db)])
    db.commit()
    return new_groups(db, new_account)["Stadtkapelle Beispielstadt"], notes


def letters_of(db: Session, group: Group) -> dict[str, CommitteeLetter]:
    """Reads the letters of a group.

    :param db: Database session of the test.
    :param group: The group.
    :return: Letters by subject.
    """
    found = db.scalars(select(CommitteeLetter).where(CommitteeLetter.group_id == group.id))
    return {letter.subject: letter for letter in found}


def page_texts(content: bytes) -> list[str]:
    """Reads the pages of a PDF.

    :param content: The PDF.
    :return: Text per page.
    """
    with pymupdf.open(stream=content, filetype="pdf") as document:
        return [page.get_text() for page in document]


def test_a_sent_letter_keeps_its_pdf_and_the_pages_of_each_recipient(
    db_session: Session, settings: Settings, tmp_path: Path, world: World
) -> None:
    account, group = world
    before, _name = letter_pdf(
        db_session, settings, group, letters_of(db_session, group)["Einladung"]
    )

    new, notes = moved(db_session, settings, account, tmp_path)

    letter = letters_of(db_session, new)["Einladung"]
    after, _name = letter_pdf(db_session, settings, new, letter)
    second = recipients(db_session, letter)[1]
    alone, _name = letter_pdf(db_session, settings, new, letter, second.id)
    assert notes == []
    assert after == before and letter.size_bytes == len(before)
    assert letter.sent_on is not None
    assert [each.page_count for each in recipients(db_session, letter)] == [3, 3]
    assert len(page_texts(alone)) == 3 and "Trachtenverein" in page_texts(alone)[0]


def test_links_lead_to_the_new_address_book_and_project(
    db_session: Session, settings: Settings, tmp_path: Path, world: World
) -> None:
    account, _group = world

    new, _notes = moved(db_session, settings, account, tmp_path)

    letters = letters_of(db_session, new)
    entry = db_session.scalars(select(Address).where(Address.group_id == new.id)).one()
    project = db_session.scalars(
        select(PlanningProject).where(PlanningProject.group_id == new.id)
    ).one()
    template = db_session.scalars(
        select(CommitteeLetterTemplate).where(CommitteeLetterTemplate.group_id == new.id)
    ).one()
    head = db_session.get_one(CommitteeSettings, new.id)
    assert letters["Entwurf"].sent_on is None and letters["Entwurf"].link_id == project.id
    assert [row.address_id for row in recipients(db_session, letters["Entwurf"])] == [entry.id]
    assert [row.address_id for row in recipients(db_session, letters["Einladung"])] == [
        entry.id,
        None,
    ]
    assert template.body == "Hallo {verein}"
    assert (head.letter_sender, head.letter_footer) == ("Stadtkapelle, Musikweg 2", "Fuß")


def _sent_entry(part: dict[str, Any]) -> dict[str, Any]:
    """Finds the sent letter in the archive.

    :param part: The committee's part.
    :return: Its entry.
    """
    return next(each for each in part["letters"] if each["sent_on"])


def _without_file(part: dict[str, Any], files: dict[str, bytes]) -> None:
    """Takes the PDF out of the archive."""
    del files[_sent_entry(part)["path"]]


def _without_path(part: dict[str, Any], files: dict[str, bytes]) -> None:
    """Lets the entry name no file."""
    del _sent_entry(part)["path"]


def _no_pdf(part: dict[str, Any], files: dict[str, bytes]) -> None:
    """Puts a page of HTML where the PDF was, with its right checksum."""
    import hashlib

    content = b"<html><script>alert(1)</script></html>"
    files[_sent_entry(part)["path"]] = content
    _sent_entry(part)["sha256"] = hashlib.sha256(content).hexdigest()


def _wrong_pages(part: dict[str, Any], files: dict[str, bytes]) -> None:
    """Claims more pages for a recipient than the PDF has."""
    _sent_entry(part)["recipients"][0]["page_count"] = 40


def _broken_day(part: dict[str, Any], files: dict[str, bytes]) -> None:
    """Names a day that does not exist."""
    _sent_entry(part)["sent_on"] = "2027-02-31"


@pytest.mark.parametrize(
    "change", [_without_file, _without_path, _no_pdf, _wrong_pages, _broken_day]
)
def test_a_letter_whose_pdf_does_not_fit_comes_back_as_a_draft(
    db_session: Session,
    settings: Settings,
    tmp_path: Path,
    world: World,
    change: Callable[[dict[str, Any], dict[str, bytes]], None],
) -> None:
    """Nobody shall take a letter for filed whose sheet cannot be opened; a note names it."""
    account, _group = world

    new, notes = moved(db_session, settings, account, tmp_path, change)

    letter = letters_of(db_session, new)["Einladung"]
    content, _name = letter_pdf(db_session, settings, new, letter)
    assert (letter.sent_on, letter.stored_name, letter.size_bytes) == (None, None, 0)
    assert all(each.page_count is None for each in recipients(db_session, letter))
    assert any("„Einladung“ ist wieder ein Entwurf" in note for note in notes)
    # Drawn anew from the text
    assert "für Brassband Musterhausen" in page_texts(content)[0]


def test_an_entry_of_the_address_book_named_twice_is_linked_once(
    db_session: Session, settings: Settings, tmp_path: Path, world: World
) -> None:
    """Tutti writes no such archive; the letter must stay a draft one can copy and change."""
    account, _group = world

    def change(part: dict[str, Any], files: dict[str, bytes]) -> None:
        """Names the club twice and an entry without an id."""
        draft = next(each for each in part["letters"] if not each["sent_on"])
        draft["recipients"] *= 2
        _sent_entry(part)["recipients"][1]["address_id"] = None

    nameless = ({"name": "Ohne Nummer"},)
    new, notes = moved(db_session, settings, account, tmp_path, change, nameless)

    letters = letters_of(db_session, new)
    links = [row.address_id for row in recipients(db_session, letters["Entwurf"])]
    assert notes == [] and links[0] is not None and links[1:] == [None]
    assert recipients(db_session, letters["Einladung"])[1].address_id is None
    copy = copy_letter(db_session, letters["Entwurf"], make_user(db_session, "Iris Beispiel"))
    assert len(recipients(db_session, copy)) == 2


def test_a_recipient_is_never_linked_to_the_book_of_another_group(
    db_session: Session, settings: Settings, tmp_path: Path, world: World
) -> None:
    """A changed archive names the entry of a sister group; its changes must not come over."""
    account, _group = world
    sister = make_group(db_session, "jugend", "Jugendkapelle", account)
    foreign = create_address(db_session, sister, AddressValues("Trachtenverein"))
    db_session.commit()

    def change(part: dict[str, Any], files: dict[str, bytes]) -> None:
        """Points the draft at the entry of the other group."""
        draft = next(each for each in part["letters"] if not each["sent_on"])
        draft["recipients"][0]["address_id"] = str(foreign.id)

    new, notes = moved(db_session, settings, account, tmp_path, change)

    (row,) = recipients(db_session, letters_of(db_session, new)["Entwurf"])
    assert notes == [] and row.address_id is None and row.name == "Brassband Musterhausen"


def test_broken_entries_become_notes_and_the_rest_arrives(
    db_session: Session, settings: Settings, tmp_path: Path, world: World
) -> None:
    account, _group = world

    def change(part: dict[str, Any], files: dict[str, bytes]) -> None:
        """Adds entries no form would take."""
        draft = next(each for each in part["letters"] if not each["sent_on"])
        part["letters"] += [
            {**draft, "id": "a", "subject": "Zu viele", "recipients": draft["recipients"] * 101},
            {**draft, "id": "b", "subject": "Ohne Tag", "written_on": None},
            {**draft, "id": "c", "subject": "Lang" * 60},
            {**draft, "id": "d", "subject": 7},
            "nichts",
        ]
        part["letter_templates"].append({"name": " ", "body": "Text"})
        part["office_settings"]["letter_footer"] = "Zeile\n" * 90

    entries = (
        {"id": "e", "name": "Ohne Mail", "email": "keine Adresse"},
        {"id": "f", "name": "Zu hoch", "address": "\n".join("123456789")},
    )
    new, notes = moved(db_session, settings, account, tmp_path, change, entries)

    names = db_session.scalars(select(Address.name).where(Address.group_id == new.id)).all()
    rows = db_session.scalars(
        select(CommitteeLetterRecipient).where(CommitteeLetterRecipient.group_id == new.id)
    ).all()
    assert set(letters_of(db_session, new)) == {"Einladung", "Entwurf"}
    assert names == ["Brassband Musterhausen"] and len(rows) == 3
    for name in ("Zu viele", "Ohne Tag", "Ohne Mail", "Zu hoch"):
        assert any(f"„{name}“" in note for note in notes), name
    assert db_session.get_one(CommitteeSettings, new.id).letter_footer == ""
