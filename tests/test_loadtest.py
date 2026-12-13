# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the load-test helpers (#189): identities, Dex configuration and seed.

The load test itself runs only locally (``loadtest/run.sh``), these tests make sure its parts fit
together: a user Dex logs in lands on the seeded user, the seed fills a small database correctly
and refuses a database with other groups, and the Locust scenarios at least compile.
"""

import base64
import importlib.util
import json
import os
import py_compile
import re
import uuid
from pathlib import Path
from types import ModuleType

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from tutti.access import load_group_context
from tutti.clock import today
from tutti.config import Settings
from tutti.filestore import file_store
from tutti.forscore import read_setlist_export
from tutti.groups.roles import COMMITTEE_KEY, standard_permissions
from tutti.loadtest.dex import APP_CLIENT, WEB_CLIENT, dex_config
from tutti.loadtest.dex import main as dex_main
from tutti.loadtest.identities import (
    dex_subject,
    group_slug,
    identities,
    identity,
)
from tutti.loadtest.seed import (
    CUSTOM_LAYOUT_HIDDEN,
    CUSTOM_LAYOUT_TILES,
    FORSCORE_PARTS,
    LOAN_TERMS,
    ONBOARDING_EVERY,
    OUTSIDE_ITEMS,
    OUTSIDE_RECIPIENTS,
    SeedError,
    SeedSize,
    forscore_sample,
    seed,
)
from tutti.loadtest.seed import main as seed_main
from tutti.loans.people import Recipient, person_loans, recipients
from tutti.loans.service import loan_kinds, own_loan_kinds
from tutti.loans.statement import build_statement
from tutti.loans.terms import editable_scopes, terms_for
from tutti.models import (
    Group,
    InventoryItem,
    InventoryMaintenance,
    Loan,
    MaintenanceKind,
    MaintenanceStatus,
    MemberInstrument,
    Membership,
    OnboardingState,
    ReportKind,
    ScoreSet,
    User,
)
from tutti.modules.inventar.service import ITEM_LOAN_KIND
from tutti.overview_prefs import normalize_prefs, read_prefs

from .factories import make_group

ROOT = Path(__file__).resolve().parent.parent
SMALL = SeedSize(
    groups=2, members=3, score_sets=4, parts=3, setlists=2, entries=3, items=20, repertoire=4
)


def test_dex_subject_matches_what_dex_sends() -> None:
    """The subject is the protobuf of user id and connector, as Dex encodes it."""
    subject = dex_subject("08a8684b-db88-4b73-90a9-3cd1661f5466")

    assert subject == "CiQwOGE4Njg0Yi1kYjg4LTRiNzMtOTBhOS0zY2QxNjYxZjU0NjYSBWxvY2Fs"
    raw = base64.urlsafe_b64decode(subject + "=" * (-len(subject) % 4))
    assert raw.endswith(b"\x12\x05local")


def test_dex_subject_refuses_long_ids() -> None:
    """Ids that need a longer length prefix are refused instead of encoded wrongly."""
    with pytest.raises(ValueError):
        dex_subject("x" * 128)


def test_identities_are_stable_and_grouped() -> None:
    """The same index gives the same user, members are numbered within their group."""
    people = identities(2, 3)

    assert len(people) == 6
    assert people[4] == identity(4, 3)
    assert [person.group for person in people] == [0, 0, 0, 1, 1, 1]
    assert [person.editor for person in people] == [True, False, False] * 2
    assert [person.inventory for person in people] == [False, True, False] * 2
    assert [person.committee for person in people] == [False, False, True] * 2
    assert len({person.subject for person in people}) == 6
    assert group_slug(7) == "lastgruppe-007"
    assert people[0].email.endswith("@loadtest.invalid")


def test_dex_config_lists_clients_and_users() -> None:
    """Both clients and every test user are in the configuration, the redirect fits the app."""
    config = dex_config(2, 3, "http://dex:5556/dex", "http://lb:8080/", "web", "app")

    clients = {client["id"]: client for client in config["staticClients"]}
    assert clients[WEB_CLIENT]["redirectURIs"] == ["http://lb:8080/auth/callback"]
    assert clients[WEB_CLIENT]["secret"] == "web"
    assert clients[APP_CLIENT]["secret"] == "app"
    assert config["oauth2"]["passwordConnector"] == "local"
    assert len(config["staticPasswords"]) == 6
    first = config["staticPasswords"][0]
    assert dex_subject(first["userID"]) == identity(0, 3).subject


def test_dex_main_takes_secrets_from_the_environment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The command writes JSON with the secrets of the environment, never of the arguments."""
    monkeypatch.setenv("LOADTEST_WEB_SECRET", "s1")
    monkeypatch.setenv("LOADTEST_APP_SECRET", "s2")
    target = tmp_path / "dex.json"

    assert dex_main([str(target), "--groups", "1", "--members", "2"]) == 0

    config = json.loads(target.read_text())
    assert [client["secret"] for client in config["staticClients"]] == ["s1", "s2"]


def test_seed_refuses_a_database_with_other_groups(db_session: Session, settings: Settings) -> None:
    """A real installation is never filled with test data."""
    make_group(db_session, "beispielstadt")

    with pytest.raises(SeedError):
        seed(db_session, settings, SMALL)

    assert db_session.scalar(select(func.count()).select_from(Group)) == 1


# Tests that only check settings of the groups leave out the bulk of the other modules; with the
# defaults every group gets meetings with snapshots, shift plans and more, and twelve groups ran
# past the timeout in the CI (#826).
GROUP_SETTINGS_ONLY = {
    "setlists": 0,
    "entries": 0,
    "returns": 0,
    "reserved": 0,
    "stocks": 0,
    "projects": 0,
    "tasks": 0,
    "checklist_items": 0,
    "notes": 0,
    "contacts": 0,
    "documents": 0,
    "helpers": 0,
    "shifts": 0,
    "full_day": 0,
    "pledges": 0,
    "reservations": 0,
    "linked_setlists": 0,
    "feedback": 0,
    "calendar_feeds": 0,
    "meetings": 0,
    "regulation_sections": 0,
    "office_seats": 0,
    "assembly_elections": 0,
    "agenda_items": 0,
    "meeting_documents": 0,
    "project_links": 0,
    "appointments": 0,
    "birthdays": 0,
}


def test_seed_gives_part_of_the_groups_loan_terms_the_inventory_keeper_may_change(
    db_session: Session, settings: Settings
) -> None:
    """Some groups have terms for scores, instruments and clothing, others none (#419)."""
    size = SeedSize(
        groups=6, members=2, score_sets=0, parts=1, items=0, repertoire=0, **GROUP_SETTINGS_ONLY
    )
    seed(db_session, settings, size)

    found = [
        terms_for(db_session, group)
        for group in db_session.scalars(select(Group).order_by(Group.slug))
    ]

    assert {} in found
    assert any(terms == {k: v.strip() for k, v in LOAN_TERMS.items()} for terms in found)
    keeper = db_session.scalars(select(User).where(User.email == identity(1, 2).email)).one()
    ctx = load_group_context(group_slug(0), keeper, db_session)
    assert {scope.key for scope in editable_scopes(ctx)} >= {
        "inventar.instrument",
        "inventar.clothing",
    }
    assert "noten" not in {scope.key for scope in editable_scopes(ctx)}


def test_seed_gives_part_of_the_groups_lines_to_sign_on_the_slip(
    db_session: Session, settings: Settings
) -> None:
    """Some groups sign their slips, others do not; the guardian line only with signatures."""
    size = SeedSize(
        groups=12, members=2, score_sets=0, parts=1, items=0, repertoire=0, **GROUP_SETTINGS_ONLY
    )
    seed(db_session, settings, size)

    found = {
        (group.slip_signatures, group.slip_guardian_line)
        for group in db_session.scalars(select(Group))
    }

    assert (False, False) in found
    assert {(True, False), (True, True)} & found
    assert (False, True) not in found


def test_locustfile_compiles() -> None:
    """The scenarios are no part of the package, at least their syntax is checked."""
    py_compile.compile(str(ROOT / "loadtest" / "locustfile.py"), doraise=True)


def test_locustfile_syncs_every_offline_part_of_the_app() -> None:
    """The app user pulls each changes endpoint the app keeps offline, the planning too (#451)."""
    text = (ROOT / "loadtest" / "locustfile.py").read_text()

    for path in ("/changes", "/inventory/changes", "/organisation/changes"):
        assert f'"/api/v1/g/[slug]{path}"' in text, path


def test_locustfile_notes_feedback_in_the_browser_and_the_app() -> None:
    """The board opens the feedback page, notes an entry there and one through the API with a
    ``client_id`` (#620).
    """
    text = (ROOT / "loadtest" / "locustfile.py").read_text()

    for name in (
        '"/g/[slug]/organisation/projects/[id]/feedback"',
        '"POST /g/[slug]/organisation/projects/[id]/feedback"',
        '"/api/v1/g/[slug]/organisation/projects/[id]/feedback"',
    ):
        assert name in text, name
    assert '"client_id": str(uuid.uuid4())' in text


def test_report_summarises_the_rounds(tmp_path: Path) -> None:
    """The summary lists each instance count and the slowest requests of every round."""
    header = "Type,Name,Request Count,Failure Count,Requests/s,50%,95%,99%\n"
    for count, p95 in ((1, 900), (2, 400)):
        (tmp_path / f"n{count}_stats.csv").write_text(
            header
            + f"GET,/g/[slug]/scores,90,1,4.5,120,{p95},1200\n"
            + "GET,/api/v1/me,10,0,0.5,20,40,60\n"
            + f",Aggregated,100,1,5.0,100,{p95},1100\n"
        )
    spec = importlib.util.spec_from_file_location("loadtest_report", ROOT / "loadtest/report.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    summary = module.report(tmp_path)

    assert "| 1 | 5.0 | 100 | 900 | 1100 | 1.0 % |" in summary
    assert "| 2 | 5.0 | 100 | 400 | 1100 | 1.0 % |" in summary
    assert summary.index("GET /g/[slug]/scores") < summary.index("GET /api/v1/me")


def load_report() -> ModuleType:
    """Loads loadtest/report.py, which is no part of the package.

    :return: The module.
    """
    spec = importlib.util.spec_from_file_location("loadtest_report", ROOT / "loadtest/report.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def write_metrics(path: Path, calls: dict[tuple[str, str, str], int]) -> None:
    """Writes a /metrics output with the counter of calls at the identity provider.

    :param path: Target file.
    :param calls: Value per source, purpose and outcome.
    """
    lines = ["# TYPE tutti_idp_calls_total counter", 'tutti_requests_total{route="/"} 7.0']
    lines += [
        f'tutti_idp_calls_total{{source="{source}",purpose="{purpose}",outcome="{outcome}"}} '
        f"{value}.0"
        for (source, purpose, outcome), value in calls.items()
    ]
    path.write_text("\n".join(lines) + "\n")


def test_report_counts_idp_calls_per_round(tmp_path: Path) -> None:
    """Instance 1 runs on into round two, its counters are taken as the difference (#377)."""
    header = "Type,Name,Request Count,Failure Count,Requests/s,50%,95%,99%\n"
    for count in (1, 2):
        (tmp_path / f"n{count}_stats.csv").write_text(header + ",Aggregated,100,0,5.0,1,2,3\n")
    write_metrics(
        tmp_path / "n1-metrics-1.txt",
        {("web", "login", "ok"): 3000, ("web", "callback", "ok"): 3000},
    )
    write_metrics(
        tmp_path / "n2-metrics-1.txt",
        {
            ("web", "login", "ok"): 4498,
            ("web", "callback", "ok"): 4509,
            ("api", "jwks", "timeout"): 2,
        },
    )
    write_metrics(
        tmp_path / "n2-metrics-2.txt",
        {("web", "login", "ok"): 1502, ("web", "callback", "ok"): 1491},
    )

    summary = load_report().report(tmp_path)

    assert "| Runde | Instanz | `login` | `callback` | `jwks` | Fehler |" in summary
    assert "| n1 | 1 | 3000 | 3000 | 0 | 0 |" in summary
    assert "| n2 | 1 | 1498 | 1509 | 2 | 2 |" in summary
    assert "| n2 | 2 | 1502 | 1491 | 0 | 0 |" in summary
    assert "| **n2 gesamt** |  | 3000 | 3000 | 2 | 2 |" in summary


def write_rounds(run_dir: Path, counts: tuple[int, ...]) -> None:
    """Writes minimal Locust statistics, one round after the other in the given order.

    :param run_dir: Directory of the run.
    :param counts: Instance counts in the order the rounds ran.
    """
    header = "Type,Name,Request Count,Failure Count,Requests/s,50%,95%,99%\n"
    for minute, count in enumerate(counts):
        path = run_dir / f"n{count}_stats.csv"
        path.write_text(header + ",Aggregated,1,0,1.0,1,2,3\n")
        os.utime(path, (1_000_000 + 60 * minute, 1_000_000 + 60 * minute))


def test_report_follows_the_order_the_rounds_ran(tmp_path: Path) -> None:
    """With --instances 2,1 the second round is n1, its counter is the difference to n2."""
    write_rounds(tmp_path, (2, 1))
    write_metrics(tmp_path / "n2-metrics-1.txt", {("web", "login", "ok"): 100})
    write_metrics(tmp_path / "n2-metrics-2.txt", {("web", "login", "ok"): 90})
    write_metrics(tmp_path / "n1-metrics-1.txt", {("web", "login", "ok"): 140})

    summary = load_report().report(tmp_path)

    assert "| n2 | 1 | 100 | 0 |" in summary
    assert "| n1 | 1 | 40 | 0 |" in summary
    assert summary.index("| n2 | 1 |") < summary.index("| n1 | 1 |")


def test_report_takes_a_reset_counter_as_it_is(tmp_path: Path) -> None:
    """A replaced container starts from zero, its value is not subtracted."""
    write_rounds(tmp_path, (1, 2))
    write_metrics(tmp_path / "n1-metrics-1.txt", {("web", "login", "ok"): 100})
    write_metrics(tmp_path / "n2-metrics-1.txt", {("web", "login", "ok"): 30})
    write_metrics(tmp_path / "n2-metrics-2.txt", {("web", "login", "ok"): 20})

    summary = load_report().report(tmp_path)

    assert "| n2 | 1 | 30 | 0 |" in summary


def test_report_counts_an_instance_started_anew_in_full(tmp_path: Path) -> None:
    """Instance 2 is gone in round n1 and new in the second n2; nothing is subtracted."""
    write_rounds(tmp_path, (2, 1, 3))
    write_metrics(tmp_path / "n2-metrics-1.txt", {("web", "login", "ok"): 10})
    write_metrics(tmp_path / "n2-metrics-2.txt", {("web", "login", "ok"): 10})
    write_metrics(tmp_path / "n1-metrics-1.txt", {("web", "login", "ok"): 30})
    for index in (1, 2, 3):
        write_metrics(tmp_path / f"n3-metrics-{index}.txt", {("web", "login", "ok"): 50})

    summary = load_report().report(tmp_path)

    assert "| n3 | 1 | 20 | 0 |" in summary
    assert "| n3 | 2 | 50 | 0 |" in summary


def test_report_keeps_the_last_state_after_an_empty_metrics_file(tmp_path: Path) -> None:
    """run.sh writes an empty file when /metrics fails; the next round still subtracts."""
    write_rounds(tmp_path, (1, 2, 3))
    write_metrics(tmp_path / "n1-metrics-1.txt", {("web", "login", "ok"): 100})
    (tmp_path / "n2-metrics-1.txt").write_text("")
    write_metrics(tmp_path / "n3-metrics-1.txt", {("web", "login", "ok"): 130})

    summary = load_report().report(tmp_path)

    assert "| n3 | 1 | 30 | 0 |" in summary


def test_report_leaves_out_idp_calls_without_metrics(tmp_path: Path) -> None:
    """Runs without metrics files get no table of calls at the identity provider."""
    header = "Type,Name,Request Count,Failure Count,Requests/s,50%,95%,99%\n"
    (tmp_path / "n1_stats.csv").write_text(header + ",Aggregated,1,0,1.0,1,2,3\n")

    assert "Anmeldeanbieter" not in load_report().report(tmp_path)


def test_seed_gives_the_keeper_people_with_open_loans(
    db_session: Session, settings: Settings
) -> None:
    """The overview "Nach Person" of the Inventarwart lists members and outside recipients (#433).

    Locust opens the overview and the page of a member or, through the anchor loan, of a
    recipient without an account, web and API alike.
    """
    # Enough items that some were never lent, as in a real run
    size = SeedSize(groups=1, members=3, score_sets=0, parts=1, items=120, repertoire=0)
    seed(db_session, settings, size)
    group = db_session.scalar(select(Group).where(Group.slug == "lastgruppe-000"))
    keeper = db_session.scalar(
        select(User)
        .join(Membership, Membership.user_id == User.id)
        .where(Membership.group_id == group.id, User.email == identity(1, size.members).email)
    )
    ctx = load_group_context(group.slug, keeper, db_session)

    rows, total = recipients(db_session, ctx)
    members = [row for row in rows if row.recipient.membership_id is not None]
    outside = {
        (row.recipient.name, row.recipient.contact): row
        for row in rows
        if row.recipient.membership_id is None
    }

    assert total == len(rows) > len(OUTSIDE_RECIPIENTS)
    assert members
    assert set(outside) == set(OUTSIDE_RECIPIENTS)
    for row in [members[0], *outside.values()]:
        sections, count = person_loans(db_session, ctx, row.recipient)
        assert count == row.open == sum(len(section.rows) for section in sections)
    assert all(row.open == OUTSIDE_ITEMS for row in outside.values())
    assert all("/loans/people/loans/" in row.path for row in outside.values())


def test_seed_gives_combined_slips_to_the_keeper_and_of_the_keeper(
    db_session: Session, settings: Settings
) -> None:
    """Locust prints the combined slip of a person and of the Inventarwart's own loans (#434)."""
    size = SeedSize(groups=1, members=3, score_sets=0, parts=1, items=120, repertoire=0)
    seed(db_session, settings, size)
    group = db_session.scalar(select(Group).where(Group.slug == "lastgruppe-000"))
    keeper = db_session.scalar(
        select(User)
        .join(Membership, Membership.user_id == User.id)
        .where(Membership.group_id == group.id, User.email == identity(1, size.members).email)
    )
    ctx = load_group_context(group.slug, keeper, db_session)
    store = file_store(settings)
    rows, _total = recipients(db_session, ctx)

    for row in rows:
        statement = build_statement(db_session, ctx, store, row.recipient, loan_kinds(ctx))
        assert statement.count == row.open
    own = build_statement(
        db_session, ctx, store, Recipient.of_membership(ctx.membership), own_loan_kinds(ctx)
    )
    assert own.count > 0


def test_seed_issues_items_to_the_keeper_and_confirms_part_of_the_issues(
    db_session: Session, settings: Settings
) -> None:
    """The Inventarwart has own equipment, part of the issues is confirmed, part is not (#421)."""
    size = SeedSize(groups=1, members=3, score_sets=0, parts=1, items=120, repertoire=0)
    seed(db_session, settings, size)
    group = db_session.scalar(select(Group).where(Group.slug == "lastgruppe-000"))
    keeper = db_session.scalar(
        select(Membership)
        .join(User, User.id == Membership.user_id)
        .where(Membership.group_id == group.id, User.email == identity(1, size.members).email)
    )

    loans = db_session.scalars(
        select(Loan).where(Loan.group_id == group.id, Loan.kind == ITEM_LOAN_KIND)
    ).all()

    assert len([loan for loan in loans if loan.recipient_membership_id == keeper.id]) >= 3
    states = {loan.confirmed_at is not None for loan in loans}
    assert states == {True, False}
    terms = terms_for(db_session, group)
    for loan in loans:
        if loan.confirmed_at is not None and terms:
            assert loan.confirmed_terms in terms.values()
        elif loan.confirmed_at is not None:
            assert loan.confirmed_terms is None


def test_seed_lets_members_report_damage_or_loss_of_part_of_their_items(
    db_session: Session, settings: Settings
) -> None:
    """Part of the items issued to members carry an open report of their member (#425)."""
    size = SeedSize(groups=1, members=3, score_sets=0, parts=1, items=150, repertoire=0)
    seed(db_session, settings, size)
    group = db_session.scalar(select(Group).where(Group.slug == "lastgruppe-000"))

    reports = db_session.scalars(
        select(InventoryMaintenance).where(
            InventoryMaintenance.group_id == group.id,
            InventoryMaintenance.report_kind.is_not(None),
        )
    ).all()
    holders = {
        loan.object_id: loan.recipient_membership_id
        for loan in db_session.scalars(
            select(Loan).where(Loan.group_id == group.id, Loan.returned_on.is_(None))
        )
    }

    assert reports
    for record in reports:
        assert record.kind == MaintenanceKind.REPAIR
        assert record.status == MaintenanceStatus.OPEN
        assert record.reported_by_membership_id == holders[record.item_id]
        assert record.reported_on <= today()
    assert {record.report_kind for record in reports} <= {ReportKind.DAMAGE, ReportKind.LOSS}


def test_seed_creates_exactly_the_wanted_items(db_session: Session, settings: Settings) -> None:
    """Rounding the shares of the areas loses no item."""
    size = SeedSize(groups=1, members=2, score_sets=0, parts=1, items=150)
    seed(db_session, settings, size)

    # The reserved parts (#435) and the stocks (#483) of Locust come on top
    total = db_session.scalar(select(func.count()).select_from(InventoryItem))
    assert total == 150 + size.reserved + size.stocks


def test_seed_command_refuses_too_few_members(tmp_path: Path) -> None:
    """Without a second member there would be no Inventarwart for Locust."""
    with pytest.raises(SystemExit):
        seed_main(["--out", str(tmp_path), "--members", "1"])


def test_overlay_mounts_resolve_from_the_project_directory() -> None:
    """Every relative bind mount of the overlay names a file that exists below the repo root.

    run.sh passes compose.yaml first, so Compose resolves relative paths of loadtest/compose.yaml
    against the repo root, not against loadtest/ (#366). A wrong path only fails on a machine with
    Docker, where Docker creates an empty directory in its place.
    """
    overlay = (ROOT / "loadtest" / "compose.yaml").read_text()
    sources = re.findall(r"^\s*source:\s*(\.\.?/\S+)\s*$", overlay, re.MULTILINE)

    assert sources, "the overlay has no relative bind mounts any more, adjust this test"
    for source in sources:
        assert (ROOT / source).is_file(), f"{source} does not exist relative to the repo root"


def test_seed_gives_the_charts_purchases_repair_costs_and_due_days(
    db_session: Session, settings: Settings
) -> None:
    """The load-test seed has purchases, paid repairs and due days, the editor is on the board."""
    size = SeedSize(groups=1, members=3, score_sets=30, parts=1, items=200)
    seed(db_session, settings, size)
    group = db_session.scalar(select(Group).where(Group.slug == "lastgruppe-000"))
    assert group is not None

    bought_items = db_session.scalars(
        select(InventoryItem).where(
            InventoryItem.group_id == group.id, InventoryItem.purchase_cost.is_not(None)
        )
    ).all()
    assert bought_items
    assert all(
        item.purchase_date is not None and item.purchase_date <= today() for item in bought_items
    )
    bought_sets = db_session.scalars(
        select(ScoreSet).where(ScoreSet.group_id == group.id, ScoreSet.purchase_cost.is_not(None))
    ).all()
    assert bought_sets
    repairs = db_session.scalars(
        select(InventoryMaintenance).where(
            InventoryMaintenance.group_id == group.id, InventoryMaintenance.cost.is_not(None)
        )
    ).all()
    assert repairs
    loans = db_session.scalars(
        select(Loan).where(
            Loan.group_id == group.id, Loan.kind == ITEM_LOAN_KIND, Loan.returned_on.is_(None)
        )
    ).all()
    assert loans
    assert all(loan.due_on is not None and loan.due_on > loan.issued_on for loan in loans)

    editor = db_session.scalar(
        select(Membership)
        .join(User, User.id == Membership.user_id)
        .where(Membership.group_id == group.id, User.email == identity(0, size.members).email)
    )
    assert editor is not None
    assert "board" in {role.key for role in editor.roles}


def test_forscore_sample_is_a_readable_export_with_one_pdf_per_part() -> None:
    """The export for Locust has one heading and, per FORSCORE_PARTS entry, a PDF with its label."""
    export = read_setlist_export(forscore_sample(), "Lasttest", 50 * 1024 * 1024)

    assert [item.title for item in export.setlist.items if item.heading] == ["Lasttest"]
    assert [exported.metadata.labels for exported in export.files] == [
        (label,) for label, _ in FORSCORE_PARTS
    ]
    assert all(exported.pdf.startswith(b"%PDF-") for exported in export.files)


def test_seed_without_reserved_items_lists_none(db_session: Session, settings: Settings) -> None:
    """``reserved=0`` turns the step of Locust off."""
    data = seed(
        db_session,
        settings,
        SeedSize(groups=1, members=2, score_sets=0, parts=1, items=20, repertoire=0, reserved=0),
    )

    assert data["groups"]["lastgruppe-000"]["reserved_items"] == []


def test_seed_without_stocks_lists_none(db_session: Session, settings: Settings) -> None:
    """``stocks=0`` turns the step of Locust off."""
    data = seed(
        db_session,
        settings,
        SeedSize(groups=1, members=2, score_sets=0, parts=1, items=20, repertoire=0, stocks=0),
    )

    assert data["groups"]["lastgruppe-000"]["stock_items"] == []


def test_seed_leaves_the_onboarding_open_for_part_of_the_members(
    db_session: Session, settings: Settings
) -> None:
    """Every ``ONBOARDING_EVERY``-th member has the onboarding still open, with instrument (#534).

    So the pages of the group check its steps under load, and "Meine Mappe" keeps its parts.
    """
    members = ONBOARDING_EVERY * 2
    size = SeedSize(groups=1, members=members, score_sets=0, parts=1, items=0, repertoire=0)
    seed(db_session, settings, size)
    group = db_session.scalar(select(Group).where(Group.slug == "lastgruppe-000"))

    rows = db_session.execute(
        select(User.onboarding, func.count(MemberInstrument.id))
        .join(Membership, Membership.user_id == User.id)
        .outerjoin(MemberInstrument, MemberInstrument.membership_id == Membership.id)
        .where(Membership.group_id == group.id)
        .group_by(User.id, User.onboarding)
    ).all()

    open_ones = [count for state, count in rows if state == OnboardingState.OPEN]
    assert len(open_ones) == members // ONBOARDING_EVERY
    assert all(count == 1 for count in open_ones)
    assert {state for state, _ in rows} == {OnboardingState.OPEN, OnboardingState.DONE}


@pytest.mark.parametrize(("share", "expected"), [(0.0, 0), (1.0, 4)])
def test_seed_gives_a_share_of_the_members_their_own_start_page(
    db_session: Session, settings: Settings, share: float, expected: int
) -> None:
    """``custom_layouts`` decides how many memberships store a layout, in the stored form (#672)."""
    size = SeedSize(
        groups=1, members=4, score_sets=0, parts=1, items=0, repertoire=0, custom_layouts=share
    )
    seed(db_session, settings, size)

    stored = db_session.scalars(
        select(Membership.overview_prefs).where(Membership.overview_prefs.is_not(None))
    ).all()

    assert len(stored) == expected
    for prefs in stored:
        assert prefs == normalize_prefs(CUSTOM_LAYOUT_TILES, CUSTOM_LAYOUT_HIDDEN)
        assert read_prefs(prefs).hidden == frozenset(CUSTOM_LAYOUT_HIDDEN)


def test_seed_plans_projects_with_packages_tasks_and_milestones(
    db_session: Session, settings: Settings
) -> None:
    """Every group gets ``projects`` projects of ``tasks`` tasks, listed for Locust (#442)."""
    from tutti.loadtest.seed import PROJECT_PACKAGES
    from tutti.models import PlanningMilestone, PlanningPackage, PlanningTask

    size = SeedSize(
        groups=1, members=2, score_sets=0, parts=1, items=0, repertoire=0, projects=2, tasks=6
    )
    data = seed(db_session, settings, size)

    projects = data["groups"]["lastgruppe-000"]["projects"]
    assert len(projects) == 2
    for model, per_project in (
        (PlanningTask, 6),
        (PlanningPackage, len(PROJECT_PACKAGES)),
        (PlanningMilestone, len(PROJECT_PACKAGES)),
    ):
        count = db_session.scalar(
            select(func.count()).select_from(model).where(model.project_id.in_(projects))
        )
        assert count == 2 * per_project
    # Every milestone waits for a task (#445); one past milestone is reached, the other overdue
    from tutti.models import PlanningDependency

    waiting = db_session.scalar(
        select(func.count())
        .select_from(PlanningDependency)
        .where(PlanningDependency.milestone_id.is_not(None))
    )
    assert waiting == 2 * len(PROJECT_PACKAGES)
    past = db_session.scalars(
        select(PlanningMilestone.reached_on).where(PlanningMilestone.due_on < today())
    ).all()
    assert len(past) == 2 and sum(day is None for day in past) == 1
    # Tasks span several days, so the schedule (#446) draws bars and not only points
    periods = db_session.execute(
        select(PlanningTask.starts_on, PlanningTask.due_on).where(
            PlanningTask.project_id.in_(projects)
        )
    ).all()
    assert all(first is not None and first < last for first, last in periods)


def test_seed_gives_every_member_open_tasks_and_part_of_the_tasks_notes(
    db_session: Session, settings: Settings
) -> None:
    """Tasks go round the members, so each finds open ones under "Meine Aufgaben" (#444)."""
    from tutti.loadtest.seed import TASK_NOTE_EVERY
    from tutti.models import Membership, ObjectEvent, PlanningTask, TaskStatus
    from tutti.modules.organisation.service import TASK_KIND

    size = SeedSize(
        groups=1, members=2, score_sets=0, parts=1, items=0, repertoire=0, projects=1, tasks=8
    )
    seed(db_session, settings, size)

    open_by_member = dict(
        db_session.execute(
            select(PlanningTask.assignee_membership_id, func.count())
            .where(PlanningTask.status.in_([TaskStatus.OPEN, TaskStatus.IN_PROGRESS]))
            .group_by(PlanningTask.assignee_membership_id)
        ).all()
    )
    members = db_session.scalars(select(Membership.id)).all()
    assert members and all(open_by_member.get(member) for member in members)
    notes = db_session.scalars(
        select(ObjectEvent).where(ObjectEvent.kind == TASK_KIND, ObjectEvent.event == "note")
    ).all()
    assert len(notes) == 8 // TASK_NOTE_EVERY
    assert all(note.note and note.actor_name for note in notes)


def test_seed_writes_two_checklists_per_project(db_session: Session, settings: Settings) -> None:
    """Every project gets a packing list and a timed run of the day, listed for Locust (#447)."""
    from tutti.models import PlanningChecklist, PlanningChecklistItem

    size = SeedSize(
        groups=1,
        members=2,
        score_sets=0,
        parts=1,
        items=0,
        repertoire=0,
        projects=2,
        tasks=3,
        checklist_items=5,
    )
    data = seed(db_session, settings, size)

    listed = data["groups"]["lastgruppe-000"]["checklists"]
    assert len(listed) == 4
    entries = db_session.scalars(select(PlanningChecklistItem)).all()
    assert len(entries) == 4 * 5
    assert sum(item.checked_at is not None for item in entries) == 4 * 2
    timed = [item.at_time for item in entries if item.at_time is not None]
    assert len(timed) == 2 * 5 and all(moment.minute % 15 == 0 for moment in timed)
    packing = db_session.scalars(
        select(PlanningChecklist).where(PlanningChecklist.package_id.is_not(None))
    ).all()
    assert len(packing) == 2


def test_seed_writes_notes_documents_and_contacts_per_project(
    db_session: Session, settings: Settings
) -> None:
    """Projects get notes, stored PDFs and linked contacts, the closed one a review (#449)."""
    from tutti.models import (
        PlanningAttachment,
        PlanningContactLink,
        PlanningNote,
        PlanningProject,
        QuotaMetric,
    )
    from tutti.modules.organisation.documents import file_key as document_key
    from tutti.quotas.usage import current

    size = SeedSize(
        groups=1,
        members=2,
        score_sets=0,
        parts=1,
        items=0,
        repertoire=0,
        projects=2,
        tasks=3,
        checklist_items=0,
        notes=3,
        contacts=7,
        documents=2,
    )
    data = seed(db_session, settings, size)

    assert len(data["groups"]["lastgruppe-000"]["contacts"]) == 7
    notes = db_session.scalars(select(PlanningNote)).all()
    assert len(notes) == 2 * 3 and any(note.package_id for note in notes)
    assert db_session.scalar(select(func.count()).select_from(PlanningContactLink)) == 2 * 5
    reviews = db_session.scalars(select(PlanningProject.review)).all()
    assert sorted(review is not None for review in reviews) == [False, True]
    store = file_store(settings)
    documents = db_session.scalars(select(PlanningAttachment)).all()
    assert len(documents) == 2 * 2
    assert all(store.size(document_key(each)) == each.size_bytes for each in documents)
    group = db_session.scalar(select(PlanningProject.group_id).limit(1))
    from tutti.models import Group

    account_id = db_session.get(Group, group).account_id
    assert current(db_session, account_id, QuotaMetric.STORAGE) >= sum(
        each.size_bytes for each in documents
    )


def test_seed_writes_helpers_and_requests(db_session: Session, settings: Settings) -> None:
    """The card index goes round the circles, every project asks a third in every state (#542)."""
    from tutti.models import PlanningPerson, PlanningRequest

    size = SeedSize(
        groups=1,
        members=2,
        score_sets=0,
        parts=1,
        items=0,
        repertoire=0,
        projects=2,
        tasks=3,
        checklist_items=0,
        helpers=30,
        templates=0,
    )
    data = seed(db_session, settings, size)

    assert len(data["groups"]["lastgruppe-000"]["helpers"]) == 30
    people = db_session.scalars(select(PlanningPerson)).all()
    assert {each.circle for each in people} == {"Aktiv", "Passiv", "Extern"}
    requests = db_session.scalars(select(PlanningRequest)).all()
    assert len(requests) == 2 * 10
    assert {each.status.value for each in requests} == {"open", "asked", "yes", "no"}
    assert all(
        (each.requested_by_name is None) == (each.status.value == "open") for each in requests
    )


def test_seed_writes_shift_plans(db_session: Session, settings: Settings) -> None:
    """Every project gets days, areas and shifts filled from the card index (#541)."""
    from tutti.models import (
        Group,
        PlanningProject,
        PlanningShift,
        PlanningShiftAssignment,
        PlanningShiftDay,
    )
    from tutti.modules.organisation.shifts import shift_plan

    size = SeedSize(
        groups=1,
        members=2,
        score_sets=0,
        parts=1,
        items=0,
        repertoire=0,
        projects=2,
        tasks=3,
        checklist_items=0,
        helpers=30,
        shifts=40,
        full_day=0,
        templates=0,
    )
    data = seed(db_session, settings, size)

    assert len(data["groups"]["lastgruppe-000"]["shift_projects"]) == 2
    assert len(db_session.scalars(select(PlanningShiftDay)).all()) == 2 * 5
    assert len(db_session.scalars(select(PlanningShift)).all()) == 2 * 40
    places = db_session.scalars(select(PlanningShiftAssignment)).all()
    assert any(each.tentative for each in places) and any(each.placeholder for each in places)
    listed = data["groups"]["lastgruppe-000"]["projects"][0]
    project = db_session.get(PlanningProject, uuid.UUID(listed))
    group = db_session.get(Group, project.group_id)
    figures = shift_plan(db_session, group, project).figures
    assert figures.open and figures.firm


def test_seed_writes_a_full_day_that_fits_one_a3_page(
    db_session: Session, settings: Settings
) -> None:
    """The first project gets a day of 12 areas, 6 blocks and 60 helpers on one A3 page (#606)."""
    import pymupdf

    from tutti.models import Group, PlanningProject
    from tutti.modules.organisation.shift_pdf import MIN_SIZE, render_shift_plan
    from tutti.modules.organisation.shifts import shift_plan
    from tutti.modules.organisation.timeline_pdf import Paper

    size = SeedSize(
        groups=1,
        members=2,
        score_sets=0,
        parts=1,
        items=0,
        repertoire=0,
        projects=2,
        tasks=3,
        checklist_items=0,
        helpers=80,
        shifts=10,
        pledges=0,
        templates=0,
    )
    data = seed(db_session, settings, size)

    # The export orders the projects by id, so the full day is looked for in all of them
    projects = [
        db_session.get(PlanningProject, uuid.UUID(each))
        for each in data["groups"]["lastgruppe-000"]["shift_projects"]
    ]
    group = db_session.get(Group, projects[0].group_id)
    project, grid = max(
        (
            (each, plan.grid(day))
            for each in projects
            for plan in [shift_plan(db_session, group, each)]
            for day in plan.days
        ),
        key=lambda pair: len(pair[1].areas),
    )
    assert len(grid.areas) == 12 and len(grid.rows) == 6
    assert (
        sum(
            len(view.entries)
            for _slot, cells in grid.rows
            for views in cells.values()
            for view in views
        )
        == 60
    )
    document = pymupdf.open(
        stream=render_shift_plan([grid], project.name, group.name, today(), paper=Paper.A3),
        filetype="pdf",
    )
    assert document.page_count == 1
    sizes = [
        span["size"]
        for block in document[0].get_text("dict")["blocks"]
        for line in block.get("lines", [])
        for span in line["spans"]
    ]
    assert min(sizes) >= MIN_SIZE - 0.01


def test_seed_writes_lists_to_bring(db_session: Session, settings: Settings) -> None:
    """Every event day gets categories and many pledges from the card index (#544)."""
    from tutti.models import Group, PlanningBringCategory, PlanningBringPledge, PlanningProject
    from tutti.modules.organisation.bring import bring_list

    size = SeedSize(
        groups=1,
        members=2,
        score_sets=0,
        parts=1,
        items=0,
        repertoire=0,
        projects=2,
        tasks=3,
        checklist_items=0,
        helpers=30,
        shifts=10,
        full_day=0,
        pledges=45,
        templates=0,
    )
    data = seed(db_session, settings, size)

    listed = data["groups"]["lastgruppe-000"]["bring_categories"]
    # Two projects with three event days of three categories each
    assert len(db_session.scalars(select(PlanningBringCategory)).all()) == 2 * 3 * 3
    assert len(listed) == 18
    pledges = db_session.scalars(select(PlanningBringPledge)).all()
    assert len(pledges) == 2 * 3 * 45
    assert any(each.tentative for each in pledges) and any(each.name for each in pledges)
    project = db_session.get(
        PlanningProject, uuid.UUID(data["groups"]["lastgruppe-000"]["projects"][0])
    )
    group = db_session.get(Group, project.group_id)
    figures = bring_list(db_session, group, project).figures
    assert figures.firm and figures.tentative and figures.pledges == 3 * 45


def test_seed_reserves_items_and_links_setlists(db_session: Session, settings: Settings) -> None:
    """Open projects reserve items for their event, every project links setlists (#453)."""
    from tutti.models import PlanningProject, PlanningReference, PlanningReservation

    size = SeedSize(
        groups=1,
        members=2,
        score_sets=3,
        parts=1,
        setlists=2,
        entries=2,
        items=10,
        repertoire=0,
        returns=0,
        reserved=0,
        stocks=0,
        projects=3,
        tasks=3,
        checklist_items=0,
        helpers=0,
        templates=0,
        reservations=4,
        linked_setlists=2,
    )
    data = seed(db_session, settings, size)

    reservations = db_session.scalars(select(PlanningReservation)).all()
    # The last of three projects is over and reserves nothing
    assert len(reservations) == 2 * 4
    assert len({row.object_id for row in reservations}) == 8
    for row in reservations:
        project = db_session.get(PlanningProject, row.project_id)
        assert row.ends_on == project.event_starts_on
    assert len(db_session.scalars(select(PlanningReference)).all()) == 3 * 2
    assert len(data["groups"]["lastgruppe-000"]["reserving_projects"]) == 2


def test_seed_saves_projects_as_templates(db_session: Session, settings: Settings) -> None:
    """Every group gets ``templates`` templates from its projects, listed for Locust (#448)."""
    from tutti.models import PlanningProject, PlanningTemplate
    from tutti.modules.organisation.blueprint import read_template

    size = SeedSize(
        groups=1,
        members=2,
        score_sets=0,
        parts=1,
        items=0,
        repertoire=0,
        projects=2,
        tasks=4,
        templates=3,
    )
    data = seed(db_session, settings, size)

    listed = data["groups"]["lastgruppe-000"]["templates"]
    assert len(listed) == 3
    templates = db_session.scalars(select(PlanningTemplate).order_by(PlanningTemplate.name)).all()
    assert [each.name for each in templates] == ["Vorlage 1", "Vorlage 2", "Vorlage 3"]
    plan = read_template(db_session, templates[0])
    assert len(plan.tasks) == 4 and plan.lead_role == "Vorsitz"
    assert {"Vorsitz", "Kassier"} <= set(plan.roles())
    first = db_session.get(
        PlanningProject, uuid.UUID(data["groups"]["lastgruppe-000"]["projects"][0])
    )
    assert first.origin_template_id == templates[0].id


def test_seed_spreads_finished_tasks_over_the_months(
    db_session: Session, settings: Settings
) -> None:
    """Finished tasks carry a moment over the last year, so the chart of finished tasks per month
    (#450) is counted over many months; open tasks have none."""
    from tutti.clock import to_local
    from tutti.models import PlanningTask, TaskStatus

    size = SeedSize(
        groups=1, members=2, score_sets=0, parts=1, items=0, repertoire=0, projects=1, tasks=30
    )
    seed(db_session, settings, size)

    tasks = db_session.scalars(select(PlanningTask)).all()
    done = [task for task in tasks if task.status == TaskStatus.DONE]
    assert done and all(task.completed_at is not None for task in done)
    assert all(task.completed_at is None for task in tasks if task.status != TaskStatus.DONE)
    months = {to_local(task.completed_at).strftime("%Y-%m") for task in done}
    assert len(months) >= 3


def test_locustfile_app_user_reads_the_overview_tiles() -> None:
    """The app user calls the overview of its group after ``/api/v1/me`` (#668)."""
    text = (ROOT / "loadtest" / "locustfile.py").read_text()

    assert '"/api/v1/g/[slug]/overview"' in text


def test_locustfile_committee_user_opens_both_routes_of_the_committee_module() -> None:
    """A Locust user with the committee role calls the page and the API route (#590)."""
    text = (ROOT / "loadtest" / "locustfile.py").read_text()

    assert '"/g/[slug]/committee"' in text
    assert '"/api/v1/g/[slug]/committee"' in text


def test_locustfile_committee_user_syncs_the_committee_in_full_and_by_cursor() -> None:
    """The committee user pulls /committee/sync with ``sync_pages`` and keeps the cursor (#601)."""
    text = (ROOT / "loadtest" / "locustfile.py").read_text()

    assert 'f"/api/v1/g/{self.slug}/committee/sync"' in text
    assert '"/api/v1/g/[slug]/committee/sync"' in text
    assert "self.committee_cursor = sync_pages(" in text
    assert "committee_cursor: str | None = None" in text


def test_locustfile_committee_user_opens_the_meetings_through_page_and_api() -> None:
    """The committee user opens the meeting list and one meeting, in browser and API (#594)."""
    text = (ROOT / "loadtest" / "locustfile.py").read_text()

    assert 'name="/g/[slug]/committee/meetings"' in text
    assert 'name="/g/[slug]/committee/meetings/[id]"' in text
    assert 'name="/api/v1/g/[slug]/committee/meetings"' in text
    assert 'name="/api/v1/g/[slug]/committee/meetings/[id]"' in text
    assert "MEETING_LINK" in text


def test_locustfile_committee_user_opens_the_verification_page_of_signed_minutes() -> None:
    """The committee user opens the verification page; a 404 of unsigned minutes is no failure."""
    text = (ROOT / "loadtest" / "locustfile.py").read_text()

    assert 'name="/g/[slug]/committee/meetings/[id]/verify"' in text
    assert "answer.status_code == 404" in text


def test_locustfile_committee_user_opens_the_signing_page_and_the_signature_routes() -> None:
    """The committee user opens ``/sign``, ``GET …/signatures`` and ``mine/signatures`` (#756)."""
    text = (ROOT / "loadtest" / "locustfile.py").read_text()

    assert 'name="/g/[slug]/committee/meetings/[id]/sign"' in text
    assert 'name="/api/v1/g/[slug]/committee/meetings/[id]/signatures"' in text
    assert 'name="/api/v1/g/[slug]/committee/mine/signatures"' in text


def test_locustfile_committee_user_takes_over_old_minutes_and_closes_the_draft() -> None:
    """The committee user posts a small PDF to ``meetings/import`` and closes a draft (#603)."""
    text = (ROOT / "loadtest" / "locustfile.py").read_text()

    assert 'f"{base}/meetings/import"' in text
    assert '"/api/v1/g/[slug]/committee/meetings/import"' in text
    assert '"/api/v1/g/[slug]/committee/meetings/[id]/import-close"' in text
    assert 'created.json()["status"] == "final"' in text


def test_locustfile_committee_user_opens_appointments_and_birthdays() -> None:
    """The committee user opens the pages and reads the API lists of dates and birthdays (#596)."""
    text = (ROOT / "loadtest" / "locustfile.py").read_text()

    assert 'name=f"/g/[slug]/committee/{part}"' in text
    assert '("appointments", "birthdays")' in text
    assert 'name=f"/api/v1/g/[slug]/committee/{part}"' in text


def test_locustfile_committee_user_keeps_the_minutes_of_the_running_meeting() -> None:
    """The committee user opens, reads and autosaves the minutes of the running meeting (#595)."""
    text = (ROOT / "loadtest" / "locustfile.py").read_text()

    assert 'name="/g/[slug]/committee/meetings/[id]/minutes"' in text
    assert 'name=f"/api/v1/g/[slug]/committee/meetings/[id]/{part}"' in text
    assert '"minutes", "checks"' in text
    assert 'name="POST /g/[slug]/committee/meetings/[id]/minutes/items/[id]"' in text
    assert '"Accept": "application/json"' in text
    assert "MINUTES_ITEM" in text


def test_locustfile_committee_user_opens_the_setup_pages_and_lists() -> None:
    """The committee user (right ``ausschuss.vorlagen``) calls setup pages and API lists (#593)."""
    text = (ROOT / "loadtest" / "locustfile.py").read_text()

    assert 'f"/g/{self.slug}/committee/{part}"' in text
    assert 'name=f"/g/[slug]/committee/{part}"' in text
    assert 'name=f"/api/v1/g/[slug]/committee/{part}"' in text
    assert "ausschuss.vorlagen" in standard_permissions(COMMITTEE_KEY)


def test_locustfile_committee_user_draws_the_minutes_pdf_rarely() -> None:
    """The committee user now and then opens the PDF of the minutes of a meeting (#599)."""
    text = (ROOT / "loadtest" / "locustfile.py").read_text()

    assert 'name="/g/[slug]/committee/meetings/[id]/minutes.pdf"' in text
    assert "def meeting_minutes_pdf" in text


def test_locustfile_committee_user_reads_the_overview_and_searches_with_changing_words() -> None:
    """The committee user calls the overview and the search with a typo and a year (#600)."""
    text = (ROOT / "loadtest" / "locustfile.py").read_text()

    assert 'name="/api/v1/g/[slug]/committee/overview"' in text
    assert 'name = "/api/v1/g/[slug]/committee/search"' in text
    assert 'name = "/g/[slug]/committee/search"' in text
    assert "random.choice(COMMITTEE_TERMS)" in text
    assert 'DATA.get("committee_terms")' in text
    assert "--meetings" in (ROOT / "loadtest" / "run.sh").read_text()


def test_locustfile_committee_user_reads_the_regulations() -> None:
    """The committee user reads the statute, as of an old day and compared, through the page and
    the API, and opens the maintenance rarely (#752)."""
    text = (ROOT / "loadtest" / "locustfile.py").read_text()

    assert 'name="/g/[slug]/committee/satzung"' in text
    assert 'name="/g/[slug]/committee/satzung/[id]?at"' in text
    assert 'name="/g/[slug]/committee/satzung/[id]/compare"' in text
    assert 'name="/api/v1/g/[slug]/committee/bylaws"' in text
    assert 'name="/g/[slug]/committee/bylaws"' in text


def test_locustfile_committee_user_opens_the_offices_through_page_and_api() -> None:
    """The committee user opens the offices, the elections due and the chronicle (#753)."""
    text = (ROOT / "loadtest" / "locustfile.py").read_text()

    assert 'name="/g/[slug]/committee/elections"' in text
    assert 'name="/g/[slug]/committee/elections?cutoff"' in text
    assert 'name="/g/[slug]/committee/office-history"' in text
    assert 'f"/api/v1/g/{self.slug}/committee/{part}"' in text
    assert '"elections-due", "offices/hints", "offices/history"' in text
    assert '("rubrics", "templates", "seats", "offices")' in text
