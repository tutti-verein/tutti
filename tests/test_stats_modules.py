# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for module figures in the statistics: modules announce figures, the nightly snapshot stores
them, and pages, overview, CSV and API show them (issue #206)."""

import logging
from collections.abc import Mapping

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

import tutti.modules
from tests.factories import add_member, make_user
from tests.helpers import log_in
from tests.test_stats import editor_of, fresh_group
from tutti.clock import today
from tutti.config import Settings
from tutti.models import Group, Role, UsageDaily
from tutti.modules import ModuleSpec
from tutti.stats.daily import bump, snapshot_group
from tutti.stats.figures import StatFigure
from tutti.stats.labels import label_for
from tutti.stats.read import group_stats, overview

THINGS = "testmod.things"
EVENTS = "testmod.events"


def fake_snapshot(db: Session, group: Group) -> Mapping[str, int]:
    """Returns a fixed snapshot value for the fake module.

    :param db: Database session, unused.
    :param group: The group, unused.
    :return: The value of the snapshot figure.
    """
    return {THINGS: 7}


def make_spec(snapshot=fake_snapshot) -> ModuleSpec:
    """Builds the fake module with one snapshot and one counting figure.

    :param snapshot: Function used as ``stat_snapshot``.
    :return: The spec.
    """
    return ModuleSpec(
        key="testmod",
        label="Testmodul",
        description="Only for tests",
        load_routers=lambda: [],
        stat_figures=(
            StatFigure(THINGS, "Dinge"),
            StatFigure(EVENTS, "Ereignisse", additive=True),
        ),
        stat_snapshot=snapshot,
    )


def register(monkeypatch: pytest.MonkeyPatch, spec: ModuleSpec | None = None) -> ModuleSpec:
    """Adds a fake module to the registry for one test.

    :param monkeypatch: Pytest fixture that restores the registry afterwards.
    :param spec: The module, a default fake by default.
    :return: The registered spec.
    """
    spec = spec or make_spec()
    monkeypatch.setattr(tutti.modules, "MODULES", (*tutti.modules.MODULES, spec))
    return spec


def group_with_module(db: Session, enabled: bool = True, slug: str = "statistik"):
    """Creates a group that has the fake module switched on or off.

    :param db: Database session of the test.
    :param enabled: Whether the group switches ``testmod`` on.
    :param slug: Slug of the group.
    :return: The group.
    """
    group = fresh_group(db, slug)
    group.enabled_modules = [*group.enabled_modules, "testmod"] if enabled else []
    db.commit()
    return group


def stored(db: Session, group: Group, metric: str) -> list[int]:
    """Reads all stored values of a figure of a group.

    :param db: Database session of the test.
    :param group: The group.
    :param metric: Name of the figure.
    :return: The values.
    """
    return list(
        db.scalars(
            select(UsageDaily.value).where(
                UsageDaily.group_id == group.id, UsageDaily.metric == metric
            )
        )
    )


def test_module_snapshot_is_written_and_read(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Expects the snapshot figure of a module to be stored and shown in its section."""
    register(monkeypatch)
    group = group_with_module(db_session)

    snapshot_group(db_session, group, today())
    db_session.commit()
    data = group_stats(db_session, group)

    section = next(s for s in data.modules if s.key == "testmod")
    things = next(f for f in section.figures if f.key == THINGS)
    assert (section.label, things.label, things.value, things.additive) == (
        "Testmodul",
        "Dinge",
        7,
        False,
    )
    assert THINGS not in data.current and EVENTS not in data.last_30_days


def test_additive_module_figure_is_summed_over_30_days(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Expects bumps of a counting figure on several days to add up in the section."""
    from datetime import timedelta

    register(monkeypatch)
    group = group_with_module(db_session)
    bump(db_session, group.account_id, group.id, EVENTS, 2)
    bump(db_session, group.account_id, group.id, EVENTS, 3, day=today() - timedelta(days=5))
    bump(db_session, group.account_id, group.id, EVENTS, 100, day=today() - timedelta(days=60))
    snapshot_group(db_session, group, today())
    db_session.commit()

    section = next(s for s in group_stats(db_session, group).modules if s.key == "testmod")
    events = next(f for f in section.figures if f.key == EVENTS)

    assert (events.value, events.additive) == (5, True)


def test_module_switched_off_has_no_section_and_no_new_snapshot(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Expects a group without the module to get no section and no stored module figure."""
    register(monkeypatch)
    group = group_with_module(db_session, enabled=False)

    snapshot_group(db_session, group, today())
    db_session.commit()

    assert stored(db_session, group, THINGS) == []
    assert all(s.key != "testmod" for s in group_stats(db_session, group).modules)


def test_switching_the_module_off_hides_the_section_of_old_values(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Expects stored values to stay but the section to disappear once the module is off."""
    register(monkeypatch)
    group = group_with_module(db_session)
    snapshot_group(db_session, group, today())
    group.enabled_modules = [m for m in group.enabled_modules if m != "testmod"]
    db_session.commit()

    assert stored(db_session, group, THINGS) == [7]
    assert all(s.key != "testmod" for s in group_stats(db_session, group).modules)


def test_failing_module_snapshot_keeps_the_core_figures(
    db_session: Session, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """Expects an exception in stat_snapshot to be logged and not to stop the core figures."""

    def broken(db: Session, group: Group) -> Mapping[str, int]:
        """Raises like a module whose snapshot is broken."""
        raise RuntimeError("module broke")

    register(monkeypatch, make_spec(broken))
    group = group_with_module(db_session)

    with caplog.at_level(logging.ERROR):
        snapshot_group(db_session, group, today())
    db_session.commit()

    assert group_stats(db_session, group).current["members"] == 0
    assert stored(db_session, group, THINGS) == []
    assert "testmod" in caplog.text


def test_unannounced_figure_is_skipped_with_the_rest_of_the_module(
    db_session: Session, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """Expects a figure the module did not announce to be logged and rolled back, core stays."""

    def sloppy(db: Session, group: Group) -> Mapping[str, int]:
        """Returns one announced figure and one figure the module did not announce."""
        return {THINGS: 3, "testmod.secret": 1}

    register(monkeypatch, make_spec(sloppy))
    group = group_with_module(db_session)

    with caplog.at_level(logging.ERROR):
        snapshot_group(db_session, group, today())
    db_session.commit()

    assert stored(db_session, group, "testmod.secret") == []
    assert stored(db_session, group, THINGS) == []
    assert group_stats(db_session, group).current["members"] == 0
    assert "testmod.secret" in caplog.text


def test_failing_module_does_not_stop_other_modules(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Expects a healthy second module to be stored although the first one fails."""

    def broken(db: Session, group: Group) -> Mapping[str, int]:
        """Raises like a module whose snapshot is broken."""
        raise RuntimeError("module broke")

    other = ModuleSpec(
        key="othermod",
        label="Anderes",
        description="Only for tests",
        load_routers=lambda: [],
        stat_figures=(StatFigure("othermod.count", "Anzahl"),),
        stat_snapshot=lambda db, group: {"othermod.count": 4},
    )
    monkeypatch.setattr(
        tutti.modules, "MODULES", (*tutti.modules.MODULES, make_spec(broken), other)
    )
    group = group_with_module(db_session)
    group.enabled_modules = [*group.enabled_modules, "othermod"]
    db_session.commit()

    snapshot_group(db_session, group, today())

    assert stored(db_session, group, "othermod.count") == [4]


def test_label_for_names_module_figures_with_the_module(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Expects module figures as '<module>: <label>', core figures unchanged, unknown as is."""
    register(monkeypatch)

    assert label_for(THINGS) == "Testmodul: Dinge"
    assert label_for(EVENTS) == "Testmodul: Ereignisse"
    assert label_for("members") == "Mitglieder"
    assert label_for("testmod.unknown") == "testmod.unknown"


def test_overview_sums_snapshots_of_the_groups_and_leaves_out_counters(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Expects the account row to hold the summed snapshot figures but no counting figure."""
    register(monkeypatch)
    first = group_with_module(db_session, slug="statistik-eins")
    second = make_group_in_account(db_session, first)
    bump(db_session, first.account_id, first.id, EVENTS, 9)
    for group in (first, second):
        snapshot_group(db_session, group, today())
    db_session.commit()

    row = next(r for r in overview(db_session) if r.name == "Statistik-Konto")
    section = next(s for s in row.modules if s.key == "testmod")

    assert [(f.key, f.value) for f in section.figures] == [(THINGS, 14)]


def test_overview_leaves_out_modules_no_group_has_on(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Expects no section of zeros for a module none of the groups of the account has on."""
    register(monkeypatch)
    group = group_with_module(db_session, slug="statistik-aus")
    group.enabled_modules = []
    db_session.commit()
    snapshot_group(db_session, group, today())
    db_session.commit()

    row = next(r for r in overview(db_session) if r.name == "Statistik-Konto")

    assert [s.key for s in row.modules] == []


def make_group_in_account(db: Session, other: Group) -> Group:
    """Creates a second group with the fake module in the account of ``other``.

    :param db: Database session of the test.
    :param other: Group whose account is used.
    :return: The new group.
    """
    from tests.factories import make_group

    group = make_group(db, "statistik-zwei", account=other.account)
    group.enabled_modules = ["testmod"]
    db.commit()
    return group


def test_api_statistics_list_module_figures(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Expects the API field 'modules' with kind 'snapshot' and 'last_30_days'."""
    from tests.api_helpers import FakeIdp, bearer, use_fake_idp

    register(monkeypatch)
    group = group_with_module(db_session)
    owner = make_user(db_session)
    group.account.owners.append(owner)
    add_member(db_session, group, owner, Role.EDITOR)
    bump(db_session, group.account_id, group.id, EVENTS, 4)
    snapshot_group(db_session, group, today())
    db_session.commit()
    idp = FakeIdp()
    use_fake_idp(client.app, settings, idp)
    headers = bearer(idp.token(sub=owner.oidc_subject, email=owner.email, groups=[]))

    body = client.get(f"/api/v1/g/{group.slug}/stats", headers=headers).json()

    section = next(m for m in body["modules"] if m["module"] == "testmod")
    assert section["label"] == "Testmodul"
    assert {f["key"]: (f["label"], f["value"], f["kind"]) for f in section["figures"]} == {
        THINGS: ("Dinge", 7, "snapshot"),
        EVENTS: ("Ereignisse", 4, "last_30_days"),
    }
    assert THINGS not in body["current"] and EVENTS not in body["last_30_days"]


def test_api_statistics_omit_a_module_that_is_off(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Expects no 'testmod' entry in the API for a group that has the module off."""
    from tests.api_helpers import FakeIdp, bearer, use_fake_idp

    register(monkeypatch)
    group = group_with_module(db_session, enabled=False)
    owner = make_user(db_session)
    add_member(db_session, group, owner, Role.EDITOR)
    snapshot_group(db_session, group, today())
    db_session.commit()
    idp = FakeIdp()
    use_fake_idp(client.app, settings, idp)
    headers = bearer(idp.token(sub=owner.oidc_subject, email=owner.email, groups=[]))

    body = client.get(f"/api/v1/g/{group.slug}/stats", headers=headers).json()

    assert all(m["module"] != "testmod" for m in body["modules"])


def test_csv_export_uses_the_module_label(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Expects the CSV to name module figures '<module>: <label>' instead of the stored key."""
    register(monkeypatch)
    group = group_with_module(db_session)
    snapshot_group(db_session, group, today())
    db_session.commit()
    log_in(client, editor_of(db_session, group), settings)

    export = client.get(f"/g/{group.slug}/admin/stats.csv")

    assert export.status_code == 200
    text = export.content.decode("utf-8-sig")
    assert "Testmodul: Dinge;7" in text and THINGS not in text
