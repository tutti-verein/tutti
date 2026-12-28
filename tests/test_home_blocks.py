# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the start page "Für mich" as a service and as API (#1365): order, hiding, rights.

Fake modules bring the blocks, so the rules are tested apart from what a module puts in; the
blocks of the real modules are in ``test_home_module_blocks.py``.
"""

import uuid

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp, api_member, bearer, use_fake_idp
from tests.factories import add_member, make_group, make_user
from tutti.access import GroupContext
from tutti.config import Settings
from tutti.home_blocks.kinds import BlockContent, HomeBlock, HomeEntry
from tutti.home_blocks.layout import (
    MAX_BLOCKS,
    HomePrefs,
    normalize_home_prefs,
    read_home_prefs,
)
from tutti.home_blocks.service import (
    UnknownBlock,
    block_places,
    home_blocks,
    move_block,
    reset_home_layout,
    save_home_layout,
    set_block_hidden,
)
from tutti.models import AccountState, Group, Membership
from tutti.modules import ModuleSpec
from tutti.overview_edit import OverviewNotCustomizable
from tutti.overview_prefs import InvalidOverviewPrefs

API = "/api/v1/g/beispiel/mine/blocks"
RIGHT = "test.lesen"


def fake_block(key: str, position: int, amount: int, permission: str | None = None) -> HomeBlock:
    """Builds a block with numbered entries.

    :param key: Key, its upper case is the heading.
    :param position: Place in the default order.
    :param amount: Number of entries.
    :param permission: Permission the member needs.
    :return: The block.
    """

    def build(db: Session, ctx: GroupContext) -> BlockContent:
        """Lists all entries, more than a page shows.

        :param db: Database session, unused.
        :param ctx: Group context, unused.
        :return: The entries and their number.
        """
        entries = [
            HomeEntry(f"{key} {number}", f"/{key}", "test", uuid.uuid4(), on_label="am")
            for number in range(1, amount + 1)
        ]
        return entries, amount

    return HomeBlock(key, key.upper(), "grid", position, f"/{key}", build, permission)


def fake_module(key: str, *blocks: HomeBlock) -> ModuleSpec:
    """Builds a module that only brings blocks.

    :param key: Key of the module.
    :param blocks: Its blocks.
    :return: The module.
    """
    return ModuleSpec(
        key=key, label=key, description=key, load_routers=list, home_blocks=blocks, tiles=()
    )


@pytest.fixture(autouse=True)
def modules(monkeypatch: pytest.MonkeyPatch) -> None:
    """Registers two modules with the blocks c, a (first) and b (second, needs a right).

    :param monkeypatch: Replaces the registry.
    """
    monkeypatch.setattr(
        "tutti.modules.MODULES",
        (
            fake_module("eins", fake_block("c", 30, 0), fake_block("a", 10, 7)),
            fake_module("zwei", fake_block("b", 20, 2, RIGHT)),
        ),
    )


@pytest.fixture
def group(db_session: Session) -> Group:
    """Creates the group ``beispiel`` with both modules on.

    :param db_session: Database session.
    :return: The group.
    """
    created = make_group(db_session, "beispiel")
    created.enabled_modules = ["eins", "zwei"]
    db_session.commit()
    return created


@pytest.fixture
def ctx(db_session: Session, group: Group) -> GroupContext:
    """Creates a member who may see every block.

    :param db_session: Database session.
    :param group: The group.
    :return: Their context.
    """
    user = make_user(db_session, "Anna")
    return GroupContext(group, user, add_member(db_session, group, user), frozenset({RIGHT}))


@pytest.fixture
def idp(app: FastAPI, settings: Settings) -> FakeIdp:
    """Connects the app to a fake identity provider.

    :param app: App under test.
    :param settings: Settings of the app.
    :return: The fake IdP.
    """
    fake = FakeIdp()
    use_fake_idp(app, settings, fake)
    return fake


def keys(ctx: GroupContext) -> list[str]:
    """Lists the blocks as the edit mode shows them, hidden ones in brackets.

    :param ctx: Group context.
    :return: Keys in the member's order.
    """
    return [f"({place.key})" if place.hidden else place.key for place in block_places(ctx)]


# --- Order, rights, content -----------------------------------------------------------------------


def test_blocks_follow_their_position_and_are_cut_to_five(
    db_session: Session, ctx: GroupContext
) -> None:
    """The position decides, not the module; the number counts all entries, also an empty block."""
    filled = home_blocks(db_session, ctx)

    assert [(each.place.key, len(each.entries), each.total, each.more) for each in filled] == [
        ("a", 5, 7, 2),
        ("b", 2, 2, 0),
        ("c", 0, 0, 0),
    ]


def test_module_right_and_membership_decide_who_has_a_block(
    db_session: Session, group: Group, ctx: GroupContext
) -> None:
    """Without the right, with the module off or without membership a block is not there."""
    without = GroupContext(group, ctx.user, ctx.membership, frozenset())
    assert keys(without) == ["a", "c"]
    group.enabled_modules = ["zwei"]
    assert keys(ctx) == ["b"]
    admin = GroupContext(
        group, ctx.user, Membership(group_id=group.id), frozenset({RIGHT}), is_member=False
    )
    assert keys(admin) == [] and home_blocks(db_session, admin) == []


# --- Layout ---------------------------------------------------------------------------------------


def test_moving_and_hiding_keep_each_other(db_session: Session, ctx: GroupContext) -> None:
    """A hidden block takes part in moves, keeps its flag and is left out on the start page."""
    assert set_block_hidden(db_session, ctx, "b", True)
    assert not set_block_hidden(db_session, ctx, "b", True)
    assert move_block(db_session, ctx, "c", "up")

    assert keys(ctx) == ["a", "c", "(b)"]
    assert [each.place.key for each in home_blocks(db_session, ctx)] == ["a", "c"]
    everything = home_blocks(db_session, ctx, include_hidden=True)
    assert [each.place.key for each in everything] == ["a", "c", "b"]
    assert ctx.membership.home_prefs == {"order": ["a", "c", "b"], "hidden": ["b"]}

    assert set_block_hidden(db_session, ctx, "b", False)
    assert reset_home_layout(db_session, ctx) and not reset_home_layout(db_session, ctx)
    assert keys(ctx) == ["a", "b", "c"] and ctx.membership.home_prefs is None


def test_a_move_at_the_edge_and_an_unknown_block_store_nothing(
    db_session: Session, group: Group, ctx: GroupContext
) -> None:
    """The first cannot go up, the last not down; a block without the right is unknown."""
    without = GroupContext(group, ctx.user, ctx.membership, frozenset())

    assert not move_block(db_session, ctx, "a", "up")
    assert not move_block(db_session, ctx, "c", "down")
    with pytest.raises(UnknownBlock):
        move_block(db_session, without, "b", "up")
    with pytest.raises(UnknownBlock):
        set_block_hidden(db_session, ctx, "Kein Schlüssel!", True)
    assert ctx.membership.home_prefs is None


def test_a_block_that_is_gone_keeps_its_place_and_flag(
    db_session: Session, group: Group, ctx: GroupContext
) -> None:
    """Changes while a module is off do not forget what was stored about its blocks."""
    save_home_layout(db_session, ctx, ["c", "b", "a"], ["b"])
    group.enabled_modules = ["eins"]
    assert keys(ctx) == ["c", "a"]

    move_block(db_session, ctx, "a", "up")
    group.enabled_modules = ["eins", "zwei"]

    assert sorted(keys(ctx)) == ["(b)", "a", "c"]
    assert keys(ctx).index("a") < keys(ctx).index("c")


def test_a_full_layout_of_other_blocks_does_not_stop_the_edit_mode(
    db_session: Session, ctx: GroupContext
) -> None:
    """The API accepts 50 keys of blocks the member lacks; they give way to the shown blocks."""
    others = [f"x{number}" for number in range(MAX_BLOCKS)]
    save_home_layout(db_session, ctx, others, others)

    assert set_block_hidden(db_session, ctx, "a", True)
    assert move_block(db_session, ctx, "a", "down")

    prefs = read_home_prefs(ctx.membership.home_prefs)
    assert len(prefs.order) == len(prefs.hidden) == MAX_BLOCKS
    assert keys(ctx) == ["b", "(a)", "c"]


def test_a_layout_is_per_membership(db_session: Session, group: Group, ctx: GroupContext) -> None:
    """Neither another member nor the same user in another group sees the change."""
    user = make_user(db_session, "Bernd")
    other = GroupContext(group, user, add_member(db_session, group, user), frozenset({RIGHT}))
    second = make_group(db_session, "zweite")
    second.enabled_modules = ["eins", "zwei"]
    there = GroupContext(
        second, ctx.user, add_member(db_session, second, ctx.user), frozenset({RIGHT})
    )

    set_block_hidden(db_session, ctx, "a", True)

    assert keys(ctx) == ["(a)", "b", "c"]
    assert keys(other) == keys(there) == ["a", "b", "c"]


def test_reading_is_lenient_and_saving_strict() -> None:
    """Broken stored values fall back to the default, malformed new ones are refused."""
    assert read_home_prefs(None) == read_home_prefs(["a"]) == HomePrefs()
    broken = {"order": ["a", 3, "a", "X Y"], "hidden": "b"}
    assert read_home_prefs(broken) == HomePrefs(("a",), frozenset())
    assert normalize_home_prefs(["a", "a", "b"], ["c", "b"]) == {
        "order": ["a", "b"],
        "hidden": ["b", "c"],
    }
    with pytest.raises(InvalidOverviewPrefs):
        normalize_home_prefs(["../x"], [])
    with pytest.raises(InvalidOverviewPrefs):
        normalize_home_prefs([], [f"k{number}" for number in range(51)])


def test_without_membership_nothing_can_be_saved(
    db_session: Session, group: Group, ctx: GroupContext
) -> None:
    """An app admin who is no member has no layout."""
    admin = GroupContext(
        group, ctx.user, Membership(group_id=group.id), frozenset(), is_member=False
    )
    for call in (
        lambda: move_block(db_session, admin, "a", "down"),
        lambda: set_block_hidden(db_session, admin, "a", True),
        lambda: reset_home_layout(db_session, admin),
        lambda: save_home_layout(db_session, admin, [], []),
    ):
        with pytest.raises(OverviewNotCustomizable):
            call()


# --- API ------------------------------------------------------------------------------------------


def test_api_lists_blocks_with_entries_and_answers_304(
    client: TestClient, db_session: Session, group: Group, idp: FakeIdp, monkeypatch
) -> None:
    """Every documented field is there; an empty block is part of the answer; unchanged is 304."""
    fixed = uuid.uuid4()
    entry = HomeEntry("Ding", "/ding/1", "eins", fixed, "Text", on_label="am", overdue=True)
    block = HomeBlock("x", "Block X", "pen", 5, "/ding", lambda db, ctx: ([entry], 1))
    monkeypatch.setattr("tutti.modules.MODULES", (fake_module("eins", block),))
    api_member(db_session, group)
    headers = bearer(idp.token())

    response = client.get(API, headers=headers)

    assert response.json() == {
        "blocks": [
            {
                "key": "x",
                "title": "Block X",
                "icon": "pen",
                "position": 0,
                "hidden": False,
                "counted": True,
                "total": 1,
                "more_path": "/ding",
                "entries": [
                    {
                        "module": "eins",
                        "id": str(fixed),
                        "label": "Ding",
                        "detail": "Text",
                        "on": None,
                        # The word before the day makes no sense without a day
                        "on_label": "",
                        "overdue": True,
                        "path": "/ding/1",
                    }
                ],
            }
        ]
    }
    again = client.get(API, headers={**headers, "If-None-Match": response.headers["etag"]})
    assert again.status_code == 304


def test_api_sets_and_resets_the_layout(
    client: TestClient, db_session: Session, group: Group, idp: FakeIdp
) -> None:
    """``PUT`` replaces the whole layout and answers with the hidden blocks too."""
    api_member(db_session, group)
    headers = bearer(idp.token())

    body = {"blocks": ["c"], "hidden": ["a", "spaeter"]}
    changed = client.put(f"{API}/preferences", json=body, headers=headers)
    normal = client.get(API, headers=headers).json()["blocks"]
    full = client.get(API, params={"include_hidden": True}, headers=headers).json()["blocks"]

    assert changed.status_code == 200 and changed.json()["blocks"] == [
        {**block, "entries": again["entries"]}
        for block, again in zip(full, changed.json()["blocks"], strict=True)
    ]
    assert [(block["key"], block["hidden"]) for block in full] == [("a", True), ("c", False)]
    assert [block["key"] for block in normal] == ["c"]
    refused = client.put(f"{API}/preferences", json={"blocks": ["X!"]}, headers=headers)
    assert refused.status_code == 422
    assert client.get(API, headers=headers).json()["blocks"][0]["key"] == "c"

    reset = client.delete(f"{API}/preferences", headers=headers).json()["blocks"]
    assert [(block["key"], block["hidden"]) for block in reset] == [("a", False), ("c", False)]


def test_api_is_closed_for_strangers_and_does_not_write_when_read_only(
    client: TestClient, db_session: Session, group: Group, idp: FakeIdp
) -> None:
    """No token 401, no membership 404, a read-only account still reads but refuses the layout."""
    assert client.get(API).status_code == 401
    make_group(db_session, "fremd")
    api_member(db_session, group)
    headers = bearer(idp.token())
    assert client.get("/api/v1/g/fremd/mine/blocks", headers=headers).status_code == 404

    group.account.state = AccountState.READ_ONLY
    db_session.commit()
    assert client.get(API, headers=headers).status_code == 200
    assert client.put(f"{API}/preferences", json={}, headers=headers).status_code == 403
    assert client.delete(f"{API}/preferences", headers=headers).status_code == 403
