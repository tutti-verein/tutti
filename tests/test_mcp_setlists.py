# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests of the MCP tools that write setlists and folders (#851).

Covers ``create_setlist``, ``update_setlist``, ``add_to_setlist``, ``remove_from_setlist`` and
``reorder_setlist`` against the real API of the test app: dry runs write nothing and show before
and after, existing entries stay, a folder takes each piece once, pieces are matched by title,
archive number or UUID without guessing, marking as played freezes, a plain member gets 403.
"""

# ruff: noqa: F811
from typing import Any

from fastapi import FastAPI
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp
from tests.factories import (
    add_heading_entry,
    add_piece_entry,
    make_group,
    make_score_set,
    make_setlist,
)
from tests.test_mcp_committee_tools import payload, run
from tests.test_mcp_server import (
    call_tool,
    error_text,
    idp,  # noqa: F401
    mcp_client,
    member,
    token,
)
from tutti.config import Settings
from tutti.mcp_server.gateway import ApiGateway
from tutti.models import Role, Setlist, SetlistEntry, SetlistKind, SetlistStatus
from tutti.models.setlist import SetlistSortMode

GROUP = {"group": "beispielstadt"}


def entry_count(db: Session) -> int:
    """Counts the entries of all setlists.

    :param db: Database session.
    :return: Number of entries.
    """
    db.expire_all()
    return db.scalar(select(func.count()).select_from(SetlistEntry)) or 0


def titles(shown: list[dict[str, Any]]) -> list[str]:
    """Names the lines of an answer.

    :param shown: Lines with ``piece`` or ``heading``.
    :return: Title or heading of each.
    """
    return [line.get("piece") or line.get("heading") for line in shown]


def test_create_dry_run_and_write(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """A setlist with a type by name and entries is planned first and then written."""
    group = make_group(db_session, "beispielstadt")
    member(db_session, group, Role.EDITOR, extra_roles=())
    make_score_set(db_session, group, "Alter Kamerad", archive_number="A-1")
    args = {
        **GROUP,
        "name": "Sommerkonzert",
        "type": "konzert",
        "event_date": "2027-07-01",
        "location": "Marktplatz",
        "entries": [{"heading": "Teil 1"}, {"piece": "A-1"}],
    }
    with mcp_client(app, settings, db_session, idp) as client:
        plan = run(client, idp, "create_setlist", args)
        assert plan["written"] is False and titles(plan["would_create"]["entries"]) == [
            "Teil 1",
            "Alter Kamerad",
        ]
        assert db_session.scalar(select(func.count()).select_from(Setlist)) == 0
        done = run(client, idp, "create_setlist", {**args, "dry_run": False})
    assert done["written"] is True and done["setlist"]["type_name"] == "Konzert"
    assert titles(done["setlist"]["entries"]) == ["Teil 1", "Alter Kamerad"]


def test_create_folder_skips_repeats_and_from_template(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """A folder takes each piece once; a template gives its entries to a new setlist."""
    group = make_group(db_session, "beispielstadt")
    member(db_session, group, Role.EDITOR, extra_roles=())
    make_score_set(db_session, group, "Alter Kamerad")
    base = make_setlist(db_session, group, "Vorlage-Quelle")
    add_heading_entry(db_session, base, "Auftakt")
    with mcp_client(app, settings, db_session, idp) as client:
        folder = run(
            client,
            idp,
            "create_setlist",
            {
                **GROUP,
                "name": "Mappe",
                "kind": "folder",
                "entries": [{"piece": "Alter Kamerad"}, {"piece": "alter kamerad"}],
                "dry_run": False,
            },
        )
        run(
            client,
            idp,
            "save_setlist_as_template",
            {**GROUP, "setlist": "Vorlage-Quelle", "name": "Std", "dry_run": False},
        )
        made = run(
            client,
            idp,
            "create_setlist",
            {**GROUP, "name": "Neu", "template": "std", "dry_run": False},
        )
        both = call_tool(
            client,
            token(idp),
            "create_setlist",
            {**GROUP, "name": "X", "template": "Std", "entries": []},
        )
    assert folder["setlist"]["kind"] == "folder"
    assert titles(folder["setlist"]["entries"]) == ["Alter Kamerad"]
    assert folder["skipped_duplicates"] == ["Alter Kamerad"]
    assert titles(made["setlist"]["entries"]) == ["Auftakt"] and made["dropped_pieces"] == []
    assert "422" in error_text(both)


def test_add_keeps_existing_entries(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """Adding at a position keeps the entries; the dry run writes nothing."""
    group = make_group(db_session, "beispielstadt")
    member(db_session, group, Role.EDITOR, extra_roles=())
    setlist = make_setlist(db_session, group, "Konzert")
    add_piece_entry(db_session, setlist, make_score_set(db_session, group, "Eins"))
    add_piece_entry(db_session, setlist, make_score_set(db_session, group, "Zwei"))
    make_score_set(db_session, group, "Drei")
    args = {**GROUP, "setlist": "konzert", "entries": [{"piece": "Drei"}, {"heading": "Pause"}]}
    with mcp_client(app, settings, db_session, idp) as client:
        plan = run(client, idp, "add_to_setlist", {**args, "position": 2})
        assert entry_count(db_session) == 2
        done = run(client, idp, "add_to_setlist", {**args, "position": 2, "dry_run": False})
        end = run(
            client,
            idp,
            "add_to_setlist",
            {**GROUP, "setlist": "Konzert", "entries": [{"heading": "Ende"}], "dry_run": False},
        )
    assert titles(plan["after"]) == ["Eins", "Drei", "Pause", "Zwei"]
    assert titles(plan["before"]) == ["Eins", "Zwei"]
    assert titles(done["setlist"]["entries"]) == ["Eins", "Drei", "Pause", "Zwei"]
    assert titles(end["setlist"]["entries"])[-1] == "Ende"


def test_folder_takes_each_piece_once(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """Adding a piece a folder has already skips it and says so."""
    group = make_group(db_session, "beispielstadt")
    member(db_session, group, Role.EDITOR, extra_roles=())
    folder = Setlist(group_id=group.id, name="Mappe", kind=SetlistKind.REPERTOIRE)
    db_session.add(folder)
    db_session.commit()
    add_piece_entry(db_session, folder, make_score_set(db_session, group, "Eins"))
    make_score_set(db_session, group, "Zwei")
    with mcp_client(app, settings, db_session, idp) as client:
        done = run(
            client,
            idp,
            "add_to_setlist",
            {
                **GROUP,
                "setlist": "Mappe",
                "entries": [{"piece": "Eins"}, {"piece": "Zwei"}, {"piece": "Zwei"}],
                "dry_run": False,
            },
        )
    assert done["skipped_duplicates"] == ["Eins", "Zwei"]
    assert titles(done["setlist"]["entries"]) == ["Eins", "Zwei"]


def test_piece_matching_is_never_a_guess(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """Archive number and UUID match one piece; ambiguous and unknown pieces are errors."""
    group = make_group(db_session, "beispielstadt")
    member(db_session, group, Role.EDITOR, extra_roles=())
    make_setlist(db_session, group, "Konzert")
    one = make_score_set(db_session, group, "Marsch Nr. 1", archive_number="M-1")
    make_score_set(db_session, group, "Marsch Nr. 2", archive_number="M-2")
    with mcp_client(app, settings, db_session, idp) as client:

        def plan(piece: str) -> Any:
            return call_tool(
                client,
                token(idp),
                "add_to_setlist",
                {**GROUP, "setlist": "Konzert", "entries": [{"piece": piece}]},
            )

        by_number = payload_of(plan("m-2"))
        by_id = payload_of(plan(str(one.id)))
        ambiguous = plan("Marsch")
        unknown = plan("Nirgends")
    assert titles(by_number["added"]) == ["Marsch Nr. 2"]
    assert titles(by_id["added"]) == ["Marsch Nr. 1"]
    assert "409" in error_text(ambiguous) and "M-1" in error_text(ambiguous)
    assert "M-2" in error_text(ambiguous) and "404" in error_text(unknown)


def payload_of(result: Any) -> Any:
    """Reads the JSON answer of a tool result.

    :param result: Result of ``call_tool``.
    :return: The parsed answer.
    """
    return payload(result)


def test_remove_and_reorder(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """Removing by piece and heading and moving by position keep the other entries."""
    group = make_group(db_session, "beispielstadt")
    member(db_session, group, Role.EDITOR, extra_roles=())
    setlist = make_setlist(db_session, group, "Konzert")
    for text in ("Eins", "Zwei", "Drei"):
        add_piece_entry(db_session, setlist, make_score_set(db_session, group, text))
    add_heading_entry(db_session, setlist, "Pause")
    with mcp_client(app, settings, db_session, idp) as client:
        moved = run(
            client,
            idp,
            "reorder_setlist",
            {
                **GROUP,
                "setlist": "Konzert",
                "moves": [{"piece": "Drei", "to_position": 1}, {"position": 4, "to_position": 2}],
                "dry_run": False,
            },
        )
        gone = run(
            client,
            idp,
            "remove_from_setlist",
            {
                **GROUP,
                "setlist": "Konzert",
                "entries": [{"heading": "pause"}, {"piece": "Zwei"}],
                "dry_run": False,
            },
        )
        missing = call_tool(
            client,
            token(idp),
            "remove_from_setlist",
            {**GROUP, "setlist": "Konzert", "entries": [{"position": 9}]},
        )
    assert titles(moved["setlist"]["entries"]) == ["Drei", "Pause", "Eins", "Zwei"]
    assert titles(gone["setlist"]["entries"]) == ["Drei", "Eins"]
    assert "404" in error_text(missing)


def test_update_and_played_is_frozen(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """Details change without touching entries; played freezes, reopening releases."""
    group = make_group(db_session, "beispielstadt")
    member(db_session, group, Role.EDITOR, extra_roles=())
    setlist = make_setlist(db_session, group, "Konzert")
    add_piece_entry(db_session, setlist, make_score_set(db_session, group, "Eins"))
    with mcp_client(app, settings, db_session, idp) as client:
        plan = run(client, idp, "update_setlist", {**GROUP, "setlist": "Konzert", "name": "Neu"})
        db_session.expire_all()
        assert db_session.get(Setlist, setlist.id).name == "Konzert"
        renamed = run(
            client,
            idp,
            "update_setlist",
            {**GROUP, "setlist": "Konzert", "name": "Neu", "location": "Halle", "dry_run": False},
        )
        play_plan = run(
            client, idp, "update_setlist", {**GROUP, "setlist": "Neu", "status": "played"}
        )
        db_session.expire_all()
        assert db_session.get(Setlist, setlist.id).status == SetlistStatus.PLANNED
        played = run(
            client,
            idp,
            "update_setlist",
            {**GROUP, "setlist": "Neu", "status": "played", "dry_run": False},
        )
        frozen_rename = call_tool(
            client, token(idp), "update_setlist", {**GROUP, "setlist": "Neu", "name": "Anders"}
        )
        frozen_add = call_tool(
            client,
            token(idp),
            "add_to_setlist",
            {**GROUP, "setlist": "Neu", "entries": [{"heading": "X"}]},
        )
        reopened = run(
            client,
            idp,
            "update_setlist",
            {**GROUP, "setlist": "Neu", "status": "planned", "location": "Saal", "dry_run": False},
        )
    assert plan["changes"]["name"] == {"from": "Konzert", "to": "Neu"}
    assert renamed["setlist"]["location"] == "Halle" and titles(renamed["setlist"]["entries"]) == [
        "Eins"
    ]
    assert "frozen_after" in play_plan and played["setlist"]["status"] == "played"
    assert "409" in error_text(frozen_rename) and "409" in error_text(frozen_add)
    assert reopened["setlist"]["status"] == "planned"
    assert reopened["setlist"]["location"] == "Saal"


def test_type_by_name_and_unknown(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """A type is changed by name; an unknown type is a 404 that names the types."""
    group = make_group(db_session, "beispielstadt")
    member(db_session, group, Role.EDITOR, extra_roles=())
    make_setlist(db_session, group, "Konzert")
    with mcp_client(app, settings, db_session, idp) as client:
        changed = run(
            client,
            idp,
            "update_setlist",
            {**GROUP, "setlist": "Konzert", "type": "Probe", "dry_run": False},
        )
        unknown = call_tool(
            client, token(idp), "update_setlist", {**GROUP, "setlist": "Konzert", "type": "Zirkus"}
        )
    assert changed["setlist"]["type_name"] == "Probe" and "404" in error_text(unknown)


def test_plain_member_gets_403(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """A member without ``noten.schreiben`` is refused, also in a dry run."""
    group = make_group(db_session, "beispielstadt")
    member(db_session, group)
    make_setlist(db_session, group, "Konzert")
    with mcp_client(app, settings, db_session, idp) as client:
        results = [
            call_tool(client, token(idp), "create_setlist", {**GROUP, "name": "X"}),
            call_tool(
                client, token(idp), "update_setlist", {**GROUP, "setlist": "Konzert", "name": "Y"}
            ),
            call_tool(
                client,
                token(idp),
                "add_to_setlist",
                {**GROUP, "setlist": "Konzert", "entries": [{"heading": "Z"}], "dry_run": False},
            ),
        ]
    assert all("403" in error_text(result) for result in results)
    assert db_session.scalar(select(func.count()).select_from(Setlist)) == 1


def before_reread(monkeypatch: Any, change: Any) -> None:
    """Runs ``change`` once before the second ``GET`` of the same path, like a concurrent writer.

    The tools read a setlist to plan and again right before the ``PUT``; the change lands between.

    :param monkeypatch: The pytest fixture.
    :param change: Function without arguments that changes the database.
    """
    original = ApiGateway.call
    seen: set[str] = set()
    fired: list[bool] = []

    async def wrapper(
        self: ApiGateway, user: Any, method: str, path: str, *args: Any, **kwargs: Any
    ) -> Any:
        """Applies the change before the re-read of a path already read.

        :param self: The gateway.
        :param user: Member of the call.
        :param method: HTTP method.
        :param path: Path of the request.
        :param args: Further positional arguments.
        :param kwargs: Further keyword arguments.
        :return: The answer of the original call.
        """
        if method.upper() == "GET":
            if path in seen and not fired:
                fired.append(True)
                change()
            seen.add(path)
        return await original(self, user, method, path, *args, **kwargs)

    monkeypatch.setattr(ApiGateway, "call", wrapper)


def test_concurrent_entry_change_is_409_and_detail_change_is_kept(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp, monkeypatch: Any
) -> None:
    """Changed entries between plan and write give 409; a changed place survives the write."""
    group = make_group(db_session, "beispielstadt")
    member(db_session, group, Role.EDITOR, extra_roles=())
    setlist = make_setlist(db_session, group, "Konzert")
    add_piece_entry(db_session, setlist, make_score_set(db_session, group, "Eins"))
    args = {**GROUP, "setlist": "Konzert", "entries": [{"heading": "Ende"}], "dry_run": False}
    with mcp_client(app, settings, db_session, idp) as client:
        before_reread(monkeypatch, lambda: add_heading_entry(db_session, setlist, "Fremd"))
        clash = call_tool(client, token(idp), "add_to_setlist", args)
        db_session.expire_all()
        assert "409" in error_text(clash)
        assert [entry.text for entry in db_session.get(Setlist, setlist.id).entries][-1] == "Fremd"
        assert entry_count(db_session) == 2

        def move_place() -> None:
            """Changes the place like another editor."""
            db_session.get(Setlist, setlist.id).location = "Neue Halle"
            db_session.commit()

        before_reread(monkeypatch, move_place)
        done = payload_of(call_tool(client, token(idp), "add_to_setlist", args))
    assert done["setlist"]["location"] == "Neue Halle"
    assert titles(done["setlist"]["entries"])[-1] == "Ende"


def test_remove_and_reorder_dry_runs_write_nothing(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """Dry runs of removing and moving leave the entries as they are."""
    group = make_group(db_session, "beispielstadt")
    member(db_session, group, Role.EDITOR, extra_roles=())
    setlist = make_setlist(db_session, group, "Konzert")
    one = make_score_set(db_session, group, "Eins")
    two = make_score_set(db_session, group, "Zwei")
    add_piece_entry(db_session, setlist, one)
    add_piece_entry(db_session, setlist, two)
    with mcp_client(app, settings, db_session, idp) as client:
        removal = run(
            client,
            idp,
            "remove_from_setlist",
            {**GROUP, "setlist": "Konzert", "entries": [{"piece": "Eins"}]},
        )
        move = run(
            client,
            idp,
            "reorder_setlist",
            {**GROUP, "setlist": "Konzert", "moves": [{"piece": "Zwei", "to_position": 1}]},
        )
    assert removal["written"] is False and move["written"] is False
    assert titles(move["after"]) == ["Zwei", "Eins"]
    assert entry_count(db_session) == 2
    db_session.expire_all()
    stored = sorted(db_session.get(Setlist, setlist.id).entries, key=lambda e: e.position)
    assert [e.score_set_id for e in stored] == [one.id, two.id]


def test_reorder_in_alphabetical_folder_is_409_and_locate_lists_candidates(
    app: FastAPI, settings: Settings, db_session: Session, idp: FakeIdp
) -> None:
    """A folder sorted alphabetically cannot be reordered; a shared title part is ambiguous."""
    group = make_group(db_session, "beispielstadt")
    member(db_session, group, Role.EDITOR, extra_roles=())
    folder = Setlist(
        group_id=group.id,
        name="Mappe",
        kind=SetlistKind.REPERTOIRE,
        sort_mode=SetlistSortMode.ALPHABETICAL,
    )
    db_session.add(folder)
    db_session.commit()
    add_piece_entry(db_session, folder, make_score_set(db_session, group, "Marsch A"))
    add_piece_entry(db_session, folder, make_score_set(db_session, group, "Marsch B"))
    with mcp_client(app, settings, db_session, idp) as client:
        moved = call_tool(
            client,
            token(idp),
            "reorder_setlist",
            {**GROUP, "setlist": "Mappe", "moves": [{"position": 2, "to_position": 1}]},
        )
        ambiguous = call_tool(
            client,
            token(idp),
            "remove_from_setlist",
            {**GROUP, "setlist": "Mappe", "entries": [{"piece": "Marsch"}]},
        )
    assert "409" in error_text(moved)
    text = error_text(ambiguous)
    assert "409" in text and "Marsch A" in text and "Marsch B" in text
