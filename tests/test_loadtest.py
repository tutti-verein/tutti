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
from pathlib import Path
from types import ModuleType

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from tutti.auth.oidc import apply_claims
from tutti.clock import today
from tutti.config import Settings
from tutti.filestore import file_store
from tutti.forscore import read_setlist_export
from tutti.loadtest.dex import APP_CLIENT, WEB_CLIENT, dex_config
from tutti.loadtest.dex import main as dex_main
from tutti.loadtest.identities import (
    dex_subject,
    group_slug,
    identities,
    identity,
)
from tutti.loadtest.seed import (
    FORSCORE_BACKUP_LIBRARY,
    FORSCORE_BACKUP_UNKNOWN,
    FORSCORE_PARTS,
    SeedError,
    SeedSize,
    forscore_backup_sample,
    forscore_sample,
    seed,
)
from tutti.loadtest.seed import main as seed_main
from tutti.models import (
    Group,
    InventoryItem,
    InventoryMaintenance,
    Loan,
    MemberInstrument,
    Membership,
    Piece,
    QuotaMetric,
    Role,
    ScoreFile,
    ScoreSet,
    Setlist,
    SetlistEntry,
    SetlistEntryKind,
    SetlistKind,
    SetlistSortMode,
    User,
)
from tutti.modules.inventar.service import ITEM_LOAN_KIND
from tutti.modules.noten.forscore_sync.service import Selection, analyze
from tutti.modules.noten.forscore_sync.source import read_source
from tutti.musical_keys import KEY_CHOICES, MusicalKey, check_tempo, clean_time_signature
from tutti.quotas.usage import current
from tutti.storage import score_file_key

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


def test_seed_fills_a_small_database(db_session: Session, settings: Settings) -> None:
    """Groups, accounts, members, score sets, files on disk and setlists are all there."""
    data = seed(db_session, settings, SMALL)

    groups = db_session.scalars(select(Group).order_by(Group.slug)).all()
    assert [group.slug for group in groups] == ["lastgruppe-000", "lastgruppe-001"]
    assert len({group.account_id for group in groups}) == 2
    group = groups[0]
    memberships = db_session.scalars(
        select(Membership).where(Membership.group_id == group.id)
    ).all()
    assert len(memberships) == 3
    assert sorted(membership.role for membership in memberships) == [
        Role.EDITOR,
        Role.MEMBER,
        Role.MEMBER,
    ]
    assert (
        db_session.scalar(
            select(func.count())
            .select_from(MemberInstrument)
            .join(Membership)
            .where(Membership.group_id == group.id)
        )
        == 3
    )
    files = db_session.execute(
        select(ScoreFile, ScoreSet.group_id).join(ScoreSet).where(ScoreSet.group_id == group.id)
    ).all()
    assert len(files) == 4 * 3
    store = file_store(settings)
    score_file = files[0][0]
    key = score_file_key(group.id, score_file.score_set_id, score_file.stored_name)
    with store.local_path(key) as path:
        assert path.read_bytes().startswith(b"%PDF")
    assert (
        db_session.scalar(
            select(func.count())
            .select_from(SetlistEntry)
            .join(Setlist)
            .where(Setlist.group_id == group.id, Setlist.kind != SetlistKind.REPERTOIRE)
        )
        == 2 * 3
    )
    # One repertoire folder with every piece in categories, sorted by title within each (#408)
    folder = db_session.scalars(
        select(Setlist).where(Setlist.group_id == group.id, Setlist.kind == SetlistKind.REPERTOIRE)
    ).one()
    assert folder.sort_mode == SetlistSortMode.ALPHABETICAL
    pieces = [entry for entry in folder.entries if entry.kind == SetlistEntryKind.PIECE]
    assert len(pieces) == 4
    titles: list[list[str]] = [[]]
    for entry in folder.entries:
        if entry.kind == SetlistEntryKind.HEADING:
            titles.append([])
        else:
            titles[-1].append(entry.score_set.piece.title.casefold())
    assert all(block == sorted(block) for block in titles)
    # The storage counter was corrected although the files bypassed the mapper events
    assert current(db_session, group.account_id, QuotaMetric.STORAGE) == sum(
        row[0].size_bytes for row in files
    )

    assert sorted(data["groups"]) == ["lastgruppe-000", "lastgruppe-001"]
    assert len(data["groups"]["lastgruppe-000"]["score_sets"]) == 4
    assert len(data["groups"]["lastgruppe-000"]["score_sets"][0]["files"]) == 3
    assert len(data["groups"]["lastgruppe-000"]["setlists"]) == 3
    # One of them is the repertoire folder, the only kind with a table of contents
    assert len(data["groups"]["lastgruppe-000"]["repertoire"]) == 1
    assert (
        data["groups"]["lastgruppe-000"]["repertoire"][0]
        in (data["groups"]["lastgruppe-000"]["setlists"])
    )
    assert len(data["users"]) == 6
    assert data["users"][0] == {
        "email": identity(0, 3).email,
        "group": "lastgruppe-000",
        "editor": True,
        "inventory": False,
    }
    assert data["users"][1]["inventory"] is True
    assert {item["path"] for item in data["groups"]["lastgruppe-000"]["items"]} >= {
        "instruments",
        "uniforms",
    }


def test_seed_skips_groups_already_there(db_session: Session, settings: Settings) -> None:
    """A second run creates nothing new, so an interrupted seed can be started again."""
    seed(db_session, settings, SMALL)

    seed(db_session, settings, SMALL)

    assert db_session.scalar(select(func.count()).select_from(Group)) == 2


def test_seed_refuses_a_database_with_other_groups(db_session: Session, settings: Settings) -> None:
    """A real installation is never filled with test data."""
    make_group(db_session, "beispielstadt")

    with pytest.raises(SeedError):
        seed(db_session, settings, SMALL)

    assert db_session.scalar(select(func.count()).select_from(Group)) == 1


def test_login_of_a_test_user_finds_the_seeded_member(
    db_session: Session, settings: Settings
) -> None:
    """The claims Dex sends map onto the seeded user and its membership, no second user."""
    seed(db_session, settings, SMALL)
    person = identity(4, SMALL.members)

    user = apply_claims(
        db_session, {"sub": person.subject, "email": person.email, "name": person.name}, settings
    )

    membership = db_session.scalar(select(Membership).where(Membership.user_id == user.id))
    assert membership is not None
    assert membership.group.slug == "lastgruppe-001"


def test_locustfile_compiles() -> None:
    """The scenarios are no part of the package, at least their syntax is checked."""
    py_compile.compile(str(ROOT / "loadtest" / "locustfile.py"), doraise=True)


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


def test_seed_fills_the_inventory(db_session: Session, settings: Settings) -> None:
    """Every area has items, some are issued to members, member 1 runs the inventory."""
    seed(db_session, settings, SMALL)
    group = db_session.scalar(select(Group).where(Group.slug == "lastgruppe-000"))
    assert group is not None

    assert "inventar" in group.enabled_modules
    items = db_session.scalars(
        select(InventoryItem).where(InventoryItem.group_id == group.id)
    ).all()
    assert {item.area for item in items} == {
        "instrument",
        "uniform",
        "sheet_music",
        "technology",
        "event",
        "other",
    }
    assert all(item.quantity == 1 for item in items if item.area in ("instrument", "uniform"))
    loans = db_session.scalars(
        select(Loan).where(Loan.group_id == group.id, Loan.kind == ITEM_LOAN_KIND)
    ).all()
    assert loans
    assert all(
        loan.returned_on is None and loan.recipient_membership_id is not None for loan in loans
    )
    keeper = db_session.scalar(
        select(Membership)
        .join(User, User.id == Membership.user_id)
        .where(Membership.group_id == group.id, User.email == identity(1, SMALL.members).email)
    )
    assert keeper is not None
    assert "inventar" in {role.key for role in keeper.roles}


def test_seed_creates_exactly_the_wanted_items(db_session: Session, settings: Settings) -> None:
    """Rounding the shares of the areas loses no item."""
    seed(db_session, settings, SeedSize(groups=1, members=2, score_sets=0, parts=1, items=150))

    assert db_session.scalar(select(func.count()).select_from(InventoryItem)) == 150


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


def test_seed_gives_every_piece_a_valid_key_time_signature_and_tempo(
    db_session: Session, settings: Settings
) -> None:
    """Each load-test piece has a known key code, a valid time signature and a tempo in range."""
    seed(db_session, settings, SMALL)

    pieces = db_session.scalars(select(Piece)).all()

    assert pieces
    for piece in pieces:
        assert piece.musical_key is not None
        assert MusicalKey.from_code(piece.musical_key) in KEY_CHOICES
        assert clean_time_signature(piece.time_signature) == piece.time_signature
        assert piece.tempo_bpm is not None
        assert check_tempo(piece.tempo_bpm) == piece.tempo_bpm


def test_forscore_sample_is_a_readable_export_with_one_pdf_per_part() -> None:
    """The export for Locust has one heading and, per FORSCORE_PARTS entry, a PDF with its label."""
    export = read_setlist_export(forscore_sample(), "Lasttest", 50 * 1024 * 1024)

    assert [item.title for item in export.setlist.items if item.heading] == ["Lasttest"]
    assert [exported.metadata.labels for exported in export.files] == [
        (label,) for label, _ in FORSCORE_PARTS
    ]
    assert all(exported.pdf.startswith(b"%PDF-") for exported in export.files)


def test_forscore_backup_sample_matches_seeded_pieces(
    db_session: Session, settings: Settings
) -> None:
    """The backup for Locust finds the seeded pieces, fills fields and drafts its setlist."""
    seed(db_session, settings, SMALL)
    group = db_session.scalars(select(Group)).first()
    titles = list(
        db_session.scalars(select(Piece.title).join(ScoreSet).where(ScoreSet.group_id == group.id))
    )

    source = read_source("Lasttest.4sb", forscore_backup_sample(titles), 50 * 1024 * 1024)
    report = analyze(db_session, group, source, Selection(FORSCORE_BACKUP_LIBRARY, (0,)))

    assert report.count("missing") == FORSCORE_BACKUP_UNKNOWN
    assert report.count("matched") >= len(set(titles)) // 2
    assert report.changed_fields > 0
    assert report.setlists[0].lines[0].kind == SetlistEntryKind.HEADING
