# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the personal layout of the overview page (#672): order, hiding, merging, operations."""

from types import SimpleNamespace

import pytest
from sqlalchemy.orm import Session

from tests.factories import add_member, make_group, make_user
from tutti.access import GroupContext
from tutti.models import Group, Membership
from tutti.modules import ModuleSpec, OverviewArea, OverviewTile, overview_sections
from tutti.overview_edit import (
    OverviewNotCustomizable,
    UnknownOverviewKey,
    move_area,
    move_tile,
    reset_layout,
    save_layout,
    set_tile_hidden,
)
from tutti.overview_prefs import InvalidOverviewPrefs, merge_order, normalize_prefs, read_prefs
from tutti.permissions import GROUP_ADMIN


def fake_module(*extra_tiles: OverviewTile) -> ModuleSpec:
    """Builds a module with areas a, b, c and tiles a1-a3, b1-b2 and c1 (needs the board).

    :param extra_tiles: Further tiles added at the end of the module.
    :return: Module with the key ``test``.
    """
    return ModuleSpec(
        key="test",
        label="Test",
        description="Test module",
        load_routers=list,
        overview_areas=(
            OverviewArea("a", "Area A", "grid", 10),
            OverviewArea("b", "Area B", "grid", 20),
            OverviewArea("c", "Area C", "grid", 30),
        ),
        tiles=(
            OverviewTile("A1", "/a1", area="a", key="a1"),
            OverviewTile("A2", "/a2", area="a", key="a2"),
            OverviewTile("A3", "/a3", area="a", key="a3"),
            OverviewTile("B1", "/b1", area="b", key="b1"),
            OverviewTile("B2", "/b2", area="b", key="b2"),
            OverviewTile("C1", "/c1", GROUP_ADMIN, area="c", key="c1"),
            *extra_tiles,
        ),
    )


@pytest.fixture(autouse=True)
def test_module(monkeypatch) -> None:
    """Registers the fake module as the only module."""
    monkeypatch.setattr("tutti.modules.MODULES", (fake_module(),))


def stub_context(prefs: object, *, board: bool = False, is_member: bool = True) -> GroupContext:
    """Builds a context without a database whose membership carries a layout.

    :param prefs: Value of ``overview_prefs``.
    :param board: Whether the user holds the right of tile ``c1``.
    :param is_member: ``False`` for an app admin looking in.
    :return: Context for the group ``beispiel`` with the module ``test`` on.
    """
    return GroupContext(
        group=SimpleNamespace(slug="beispiel", enabled_modules=["test"]),
        user=SimpleNamespace(),
        membership=SimpleNamespace(overview_prefs=prefs),
        permissions=frozenset({GROUP_ADMIN}) if board else frozenset(),
        is_member=is_member,
    )


def layout(ctx: GroupContext, *, include_hidden: bool = False) -> list[tuple[str, list[str]]]:
    """Flattens the overview to area keys with tile keys.

    :param ctx: Context to build the overview for.
    :param include_hidden: Passed on to ``overview_sections``.
    :return: One pair per area.
    """
    return [
        (section.area.key, [link.key for link in section.tiles])
        for section in overview_sections(None, ctx, include_hidden=include_hidden)
    ]


def test_default_is_registry_order() -> None:
    """Without a layout areas follow their order value and tiles the registry."""
    assert layout(stub_context(None, board=True)) == [
        ("a", ["a1", "a2", "a3"]),
        ("b", ["b1", "b2"]),
        ("c", ["c1"]),
    ]


def test_saved_order_applies_to_areas_and_tiles() -> None:
    """The member's order wins over the registry, for areas and inside an area."""
    prefs = {"areas": ["c", "a", "b"], "tiles": {"a": ["a3", "a1", "a2"]}}

    assert layout(stub_context(prefs, board=True)) == [
        ("c", ["c1"]),
        ("a", ["a3", "a1", "a2"]),
        ("b", ["b1", "b2"]),
    ]


def test_hidden_tiles_drop_out_and_an_empty_area_goes_too() -> None:
    """Hidden tiles disappear; an area whose tiles are all hidden does too."""
    ctx = stub_context({"hidden": ["a2", "b1", "b2"]})

    assert layout(ctx) == [("a", ["a1", "a3"])]


def test_include_hidden_marks_them() -> None:
    """With ``include_hidden`` hidden tiles stay in place and carry ``hidden=True``."""
    sections = overview_sections(
        None, stub_context({"hidden": ["a2", "b1", "b2"]}), include_hidden=True
    )

    assert [(s.area.key, [(t.key, t.hidden) for t in s.tiles]) for s in sections] == [
        ("a", [("a1", False), ("a2", True), ("a3", False)]),
        ("b", [("b1", True), ("b2", True)]),
    ]


def test_rights_beat_the_layout() -> None:
    """A tile without the right is never shown: not ordered in, not as hidden, not by key."""
    prefs = {"areas": ["c", "a"], "tiles": {"c": ["c1"]}, "hidden": ["c1"]}

    assert layout(stub_context(prefs, board=False), include_hidden=True) == [
        ("a", ["a1", "a2", "a3"]),
        ("b", ["b1", "b2"]),
    ]
    assert layout(stub_context({"tiles": {"c": ["c1"]}}, board=True))[-1] == ("c", ["c1"])


def test_unknown_and_broken_entries_are_ignored() -> None:
    """Keys that no longer exist, duplicates and wrong shapes change nothing."""
    prefs = {
        "areas": ["gone", "b", "b", 7, "a"],
        "tiles": {"a": ["a2", "nope", "a2", None], "gone": ["x"], "b": "oops"},
        "hidden": ["nope", "Not A Key", 3],
    }

    assert layout(stub_context(prefs)) == [("b", ["b1", "b2"]), ("a", ["a1", "a2", "a3"])]
    assert layout(stub_context("garbage")) == layout(stub_context(None))
    assert layout(stub_context({"areas": "x", "tiles": [], "hidden": {}})) == layout(
        stub_context(None)
    )


def test_new_module_appears_despite_a_saved_layout(monkeypatch) -> None:
    """Areas and tiles the saved lists do not know show up, next to their default neighbours."""
    prefs = {
        "areas": ["b", "a"],
        "tiles": {"a": ["a3", "a1"], "b": ["b2", "b1"]},
        "hidden": ["a2"],
    }
    extra = (
        OverviewTile("A4", "/a4", area="a", key="a4"),
        OverviewTile("N1", "/n1", area="new", key="n1"),
    )
    module = fake_module(*extra)
    module = ModuleSpec(
        **{
            **module.__dict__,
            "overview_areas": (*module.overview_areas, OverviewArea("new", "New", "grid", 15)),
        }
    )
    monkeypatch.setattr("tutti.modules.MODULES", (module,))

    # The newcomers sit behind their default predecessors: a4 behind a3, "new" behind "a"
    assert layout(stub_context(prefs)) == [
        ("b", ["b2", "b1"]),
        ("a", ["a3", "a4", "a1"]),
        ("new", ["n1"]),
    ]
    # The new tile is not hidden by accident; the hidden a2 is still hidden
    assert "a2" not in dict(layout(stub_context(prefs)))["a"]


def test_merge_order_rule() -> None:
    """Newcomers go behind their default predecessor, or to the front when they lead."""
    assert merge_order(["a", "b", "c"], []) == ["a", "b", "c"]
    assert merge_order(["a", "b", "c"], ["c", "a"]) == ["c", "a", "b"]
    assert merge_order(["z", "a", "b", "c"], ["c", "b", "a"]) == ["z", "c", "b", "a"]
    assert merge_order(["a", "x", "y", "b"], ["b", "a"]) == ["b", "a", "x", "y"]
    assert merge_order(["a", "b"], ["b", "gone", "a", "b"]) == ["b", "a"]


def test_normalize_validates_and_dedupes() -> None:
    """Saving drops duplicates and empty lists and rejects malformed or oversized input."""
    assert normalize_prefs(["a", "a", "b"], {"a": ["x", "x"], "b": []}, ["h", "h"]) == {
        "areas": ["a", "b"],
        "tiles": {"a": ["x"]},
        "hidden": ["h"],
    }
    with pytest.raises(InvalidOverviewPrefs):
        normalize_prefs(["Bad Key"], {}, [])
    with pytest.raises(InvalidOverviewPrefs):
        normalize_prefs([], {"a": ["../x"]}, [])
    with pytest.raises(InvalidOverviewPrefs):
        normalize_prefs([], {"a b": ["x"]}, [])
    with pytest.raises(InvalidOverviewPrefs):
        normalize_prefs([], {}, [f"t{i}" for i in range(501)])
    with pytest.raises(InvalidOverviewPrefs):
        normalize_prefs(["a" * 41], {}, [])
    assert read_prefs(None).areas == ()


def member_context(
    db: Session, group: Group, name: str, permissions: frozenset[str]
) -> GroupContext:
    """Adds a member to a group and builds their context.

    :param db: Database session.
    :param group: Group with the module ``test`` on.
    :param name: Name of the new user.
    :param permissions: Permissions of the context.
    :return: Context with the stored membership.
    """
    user = make_user(db, name)
    return GroupContext(group, user, add_member(db, group, user), permissions)


@pytest.fixture
def groups(db_session: Session) -> tuple[Group, Group]:
    """Creates two groups with the module ``test`` on.

    :param db_session: Database session.
    :return: The groups.
    """
    made = make_group(db_session, "eins"), make_group(db_session, "zwei")
    for group in made:
        group.enabled_modules = ["test"]
    db_session.commit()
    return made


def test_hidden_tiles_still_take_part_in_moves(db_session, groups) -> None:
    """A hidden tile keeps its place and flag while others move around it."""
    ctx = member_context(db_session, groups[0], "Anna", frozenset({GROUP_ADMIN}))

    assert set_tile_hidden(db_session, ctx, "a2", True)
    assert move_tile(db_session, ctx, "a3", "up")
    assert move_area(db_session, ctx, "c", "up")

    assert layout(ctx, include_hidden=True) == [
        ("a", ["a1", "a3", "a2"]),
        ("c", ["c1"]),
        ("b", ["b1", "b2"]),
    ]
    assert layout(ctx)[0] == ("a", ["a1", "a3"])
    assert ctx.membership.overview_prefs["hidden"] == ["a2"]


def test_exact_move_sequence(db_session, groups) -> None:
    """A concrete sequence of moves yields the expected complete order."""
    ctx = member_context(db_session, groups[0], "Anna", frozenset())

    assert move_tile(db_session, ctx, "a3", "up")
    assert layout(ctx) == [("a", ["a1", "a3", "a2"]), ("b", ["b1", "b2"])]
    assert move_area(db_session, ctx, "b", "up")
    assert layout(ctx) == [("b", ["b1", "b2"]), ("a", ["a1", "a3", "a2"])]
    assert ctx.membership.overview_prefs == {
        "areas": ["b", "a"],
        "tiles": {"a": ["a1", "a3", "a2"], "b": ["b1", "b2"]},
        "hidden": [],
    }


def test_moves_at_the_edges_change_nothing(db_session, groups) -> None:
    """Moving the first item up or the last down is a no-op and stores nothing."""
    ctx = member_context(db_session, groups[0], "Anna", frozenset())

    assert not move_tile(db_session, ctx, "a1", "up")
    assert not move_tile(db_session, ctx, "a3", "down")
    assert not move_area(db_session, ctx, "a", "up")
    assert not move_area(db_session, ctx, "b", "down")
    assert ctx.membership.overview_prefs is None


def test_unknown_keys_and_rights_raise(db_session, groups) -> None:
    """Only tiles and areas the member sees can be changed; ``c1`` needs the board."""
    ctx = member_context(db_session, groups[0], "Anna", frozenset())

    for call in (
        lambda: move_tile(db_session, ctx, "nope", "up"),
        lambda: move_tile(db_session, ctx, "c1", "up"),
        lambda: move_area(db_session, ctx, "c", "up"),
        lambda: set_tile_hidden(db_session, ctx, "c1", True),
        lambda: set_tile_hidden(db_session, ctx, "", True),
    ):
        with pytest.raises(UnknownOverviewKey):
            call()
    assert ctx.membership.overview_prefs is None


def test_hide_show_and_reset(db_session, groups) -> None:
    """Hiding is repeatable, showing undoes it, reset restores the registry order."""
    ctx = member_context(db_session, groups[0], "Anna", frozenset())

    assert set_tile_hidden(db_session, ctx, "a2", True)
    assert not set_tile_hidden(db_session, ctx, "a2", True)
    assert layout(ctx)[0] == ("a", ["a1", "a3"])
    assert set_tile_hidden(db_session, ctx, "a2", False)
    assert layout(ctx)[0] == ("a", ["a1", "a2", "a3"])
    move_area(db_session, ctx, "b", "up")
    assert reset_layout(db_session, ctx)
    assert ctx.membership.overview_prefs is None
    assert not reset_layout(db_session, ctx)
    assert layout(ctx)[0][0] == "a"


def test_layout_is_per_member_and_group(db_session, groups) -> None:
    """A layout belongs to one membership: another member and another group keep the default."""
    one = member_context(db_session, groups[0], "Anna", frozenset())
    other = member_context(db_session, groups[0], "Bernd", frozenset())
    elsewhere = GroupContext(
        groups[1], one.user, add_member(db_session, groups[1], one.user), frozenset()
    )

    set_tile_hidden(db_session, one, "b1", True)
    move_area(db_session, one, "b", "up")
    db_session.commit()
    db_session.expire_all()

    assert layout(one) == [("b", ["b2"]), ("a", ["a1", "a2", "a3"])]
    assert layout(other)[0][0] == "a" and layout(other)[0][1] == ["a1", "a2", "a3"]
    assert layout(elsewhere)[0][0] == "a"
    assert db_session.get(Membership, other.membership.id).overview_prefs is None


def test_hidden_tile_stays_hidden_while_its_right_is_missing(db_session, groups) -> None:
    """A tile hidden earlier stays hidden when it comes back after a lost right."""
    board = member_context(db_session, groups[0], "Anna", frozenset({GROUP_ADMIN}))
    set_tile_hidden(db_session, board, "c1", True)
    without = GroupContext(groups[0], board.user, board.membership, frozenset())

    move_tile(db_session, without, "a2", "up")

    assert board.membership.overview_prefs["hidden"] == ["c1"]
    assert layout(board) == [("a", ["a2", "a1", "a3"]), ("b", ["b1", "b2"])]


def test_save_layout_as_a_whole(db_session, groups) -> None:
    """The API sets the complete layout; malformed input is rejected and keeps the old one."""
    ctx = member_context(db_session, groups[0], "Anna", frozenset())

    save_layout(db_session, ctx, ["b", "a"], {"a": ["a2", "a1"]}, ["b2"])

    assert layout(ctx) == [("b", ["b1"]), ("a", ["a2", "a3", "a1"])]
    with pytest.raises(InvalidOverviewPrefs):
        save_layout(db_session, ctx, ["B!"], {}, [])
    assert ctx.membership.overview_prefs["areas"] == ["b", "a"]


def test_app_admin_without_membership_gets_the_default(db_session, groups) -> None:
    """A non-member has no layout: the default shows and nothing can be saved."""
    admin = make_user(db_session, "Root", is_admin=True)
    stand_in = Membership(user_id=admin.id, group_id=groups[0].id)
    stand_in.overview_prefs = {"areas": ["b", "a"]}  # never stored; must not be read
    ctx = GroupContext(groups[0], admin, stand_in, frozenset({GROUP_ADMIN}), is_member=False)

    assert [key for key, _ in layout(ctx)] == ["a", "b", "c"]
    for call in (
        lambda: set_tile_hidden(db_session, ctx, "a1", True),
        lambda: move_tile(db_session, ctx, "a1", "down"),
        lambda: move_area(db_session, ctx, "a", "down"),
        lambda: reset_layout(db_session, ctx),
        lambda: save_layout(db_session, ctx, [], {}, []),
    ):
        with pytest.raises(OverviewNotCustomizable):
            call()
