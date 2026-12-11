# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the statistics: counting, the nightly snapshot, privacy, pages, CSV and the API."""

from contextlib import nullcontext
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.factories import add_member, make_group, make_score_set, make_user
from tests.helpers import log_in
from tests.test_accounts import add_file, pdf_bytes
from tutti.config import Settings
from tutti.groups.accounts import create_account
from tutti.models import (
    DownloadDaily,
    Membership,
    QuotaMetric,
    Role,
    ScoreSetStatus,
    UsageDaily,
)
from tutti.quotas.usage import book
from tutti.stats.daily import (
    ACCOUNT_ROW,
    RETENTION_DAYS,
    bump,
    compact,
    count_download,
    snapshot_all,
    snapshot_group,
    today,
)
from tutti.stats.read import group_stats, overview, quota_history


def fresh_group(db: Session, slug: str = "statistik"):
    """Creates a group in an account of its own, so figures of other tests do not interfere.

    :param db: Database session of the test.
    :param slug: Slug of the group.
    :return: The group.
    """
    account = create_account(db, "Statistik-Konto", [make_user(db)])
    db.commit()
    return make_group(db, slug, account=account)


def test_snapshot_counts_stock_members_and_activity(
    db_session: Session, settings: Settings
) -> None:
    group = fresh_group(db_session)
    complete = make_score_set(db_session, group, "Vollständig", status=ScoreSetStatus.COMPLETE)
    make_score_set(db_session, group, "Lückenhaft", status=ScoreSetStatus.INCOMPLETE)
    make_score_set(db_session, group, "Leer", status=ScoreSetStatus.MISSING)
    add_file(db_session, settings, complete, pdf_bytes())
    recent, stale, never = (add_member(db_session, group, make_user(db_session)) for _ in range(3))
    recent.last_seen_on = today() - timedelta(days=2)
    stale.last_seen_on = today() - timedelta(days=20)
    db_session.commit()

    snapshot_group(db_session, group, today())
    db_session.commit()
    current = group_stats(db_session, group).current

    assert (current["sets_complete"], current["sets_incomplete"], current["sets_missing"]) == (
        1,
        1,
        1,
    )
    assert current["parts"] == 1 and current["storage_bytes"] == len(pdf_bytes())
    assert (current["members"], current["active_7"], current["active_30"]) == (3, 1, 2)
    assert never.last_seen_on is None


def test_a_login_marks_the_member_seen_once_a_day(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    group = fresh_group(db_session)
    user = make_user(db_session)
    membership = add_member(db_session, group, user)
    log_in(client, user, settings)

    client.get(f"/g/{group.slug}")
    db_session.refresh(membership)

    assert membership.last_seen_on == today()


def test_downloads_are_counted_without_recording_who(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    group = fresh_group(db_session)
    user = make_user(db_session)
    add_member(db_session, group, user)
    score_set = make_score_set(db_session, group, "Beliebt")
    file = add_file(db_session, settings, score_set, pdf_bytes())
    log_in(client, user, settings)

    for _ in range(3):
        assert (
            client.get(f"/g/{group.slug}/scores/{score_set.id}/files/{file.id}").status_code == 200
        )
    snapshot_group(db_session, group, today())
    db_session.commit()
    data = group_stats(db_session, group)

    assert data.last_30_days["downloads"] == 3
    assert data.top_score_sets == [("Beliebt", 3)]
    assert data.downloads_per_day == [(today(), 3)]
    # Nothing in the statistics tables names the downloader
    for table in (UsageDaily.__table__, DownloadDaily.__table__):
        assert not {"user_id", "membership_id"} & set(table.c.keys())


def test_import_work_is_summed_and_the_share_of_unchanged_parts_follows(
    db_session: Session,
) -> None:
    group = fresh_group(db_session)
    for metric, amount in (
        ("import_jobs", 2),
        ("import_wait_seconds", 20),
        ("import_run_seconds", 100),
        ("import_parts", 10),
        ("import_parts_unchanged", 9),
    ):
        bump(db_session, group.account_id, group.id, metric, amount)
    db_session.commit()

    data = group_stats(db_session, group)

    assert data.import_unchanged_percent == 90
    assert (data.import_average_wait_seconds, data.import_average_run_seconds) == (10, 50)


def test_counting_the_same_day_adds_up(db_session: Session) -> None:
    group = fresh_group(db_session)

    bump(db_session, group.account_id, group.id, "downloads")
    bump(db_session, group.account_id, group.id, "downloads", 4)
    db_session.commit()

    assert group_stats(db_session, group).last_30_days["downloads"] == 5


def test_the_nightly_run_writes_the_quota_history_for_the_account(db_session: Session) -> None:
    group = fresh_group(db_session)
    book(db_session, group.account_id, QuotaMetric.STORAGE, 4242)

    snapshot_all(db_session)
    history = quota_history(db_session, group.account_id)

    assert history["quota_storage"] == [(today(), 4242)]
    assert history["quota_groups"] == [(today(), 1)]


def test_a_second_run_on_the_same_day_replaces_the_values(db_session: Session) -> None:
    group = fresh_group(db_session)
    add_member(db_session, group, make_user(db_session))
    snapshot_all(db_session)
    add_member(db_session, group, make_user(db_session))

    snapshot_all(db_session)

    assert group_stats(db_session, group).current["members"] == 2
    rows = db_session.scalars(
        select(UsageDaily).where(UsageDaily.group_id == group.id, UsageDaily.metric == "members")
    ).all()
    assert len(rows) == 1


def test_old_days_are_folded_into_months(db_session: Session) -> None:
    group = fresh_group(db_session)
    old = today() - timedelta(days=RETENTION_DAYS + 40)
    month = old.replace(day=1)
    for offset, (downloads, members) in enumerate(((3, 10), (4, 12))):
        day = old.replace(day=2 + offset) if old.day < 27 else old.replace(day=2 + offset)
        bump(db_session, group.account_id, group.id, "downloads", downloads, day=day)
        statement = UsageDaily(
            account_id=group.account_id, group_id=group.id, day=day, metric="members", value=members
        )
        db_session.add(statement)
    db_session.commit()

    compact(db_session, today())
    db_session.commit()
    rows = {
        row.metric: row.value
        for row in db_session.scalars(
            select(UsageDaily).where(UsageDaily.group_id == group.id, UsageDaily.day == month)
        )
    }

    assert rows == {"downloads": 7, "members": 12}
    assert (
        db_session.scalars(
            select(UsageDaily).where(UsageDaily.group_id == group.id, UsageDaily.day != month)
        ).all()
        == []
    )


def test_the_overview_shows_figures_but_neither_titles_nor_names(db_session: Session) -> None:
    group = fresh_group(db_session)
    make_score_set(db_session, group, "Geheimer Titel")
    add_member(db_session, group, make_user(db_session, "Frau Privat"))
    snapshot_all(db_session)

    rows = [row for row in overview(db_session) if row.name == "Statistik-Konto"]

    assert len(rows) == 1 and rows[0].groups == 1
    assert rows[0].figures["members"] == 1
    assert "Geheimer Titel" not in repr(rows) and "Frau Privat" not in repr(rows)


# --- pages, CSV and API


def editor_of(db: Session, group):
    """Adds an editor to a group.

    :param db: Database session of the test.
    :param group: Group to join.
    :return: The user.
    """
    user = make_user(db)
    add_member(db, group, user, Role.EDITOR)
    return user


def test_group_admin_sees_the_statistics_and_exports_them(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    group = fresh_group(db_session)
    make_score_set(db_session, group, "Eins")
    snapshot_all(db_session)
    log_in(client, editor_of(db_session, group), settings)

    page = client.get(f"/g/{group.slug}/admin/stats")
    export = client.get(f"/g/{group.slug}/admin/stats.csv")

    assert page.status_code == 200 and "Notensätze" in page.text and "Stand" in page.text
    assert export.headers["content-type"].startswith("text/csv")
    assert export.content.startswith(b"\xef\xbb\xbf") and b"Tag;Kennzahl;Wert" in export.content
    assert b"Mitglieder" in export.content


def test_the_page_before_the_first_night_says_so(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    group = fresh_group(db_session)
    log_in(client, editor_of(db_session, group), settings)

    assert "Noch keine Zahlen" in client.get(f"/g/{group.slug}/admin/stats").text


def test_plain_members_get_no_statistics(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    group = fresh_group(db_session)
    user = make_user(db_session)
    add_member(db_session, group, user)
    log_in(client, user, settings)

    assert client.get(f"/g/{group.slug}/admin/stats").status_code == 403
    assert client.get(f"/g/{group.slug}/admin/stats.csv").status_code == 403


def test_owner_sees_all_groups_of_the_account_and_exports_csv(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    owner = make_user(db_session, "Besitzer")
    account = create_account(db_session, "Verein", [owner])
    first = make_group(db_session, "orchester", "Orchester", account)
    make_group(db_session, "jugend", "Jugend", account)
    book(db_session, account.id, QuotaMetric.STORAGE, 100)
    snapshot_all(db_session)
    log_in(client, owner, settings)

    page = client.get(f"/accounts/{account.id}").text
    export = client.get(f"/accounts/{account.id}/stats.csv")

    assert "Orchester" in page and "Jugend" in page and "Verlauf gegen das Kontingent" in page
    assert b"Gruppe;Tag;Kennzahl;Wert" in export.content and b"Konto: Speicher" in export.content
    assert first.name.encode() in export.content


def test_usage_tables_scroll_in_their_own_container(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    """Wide tables must not widen the page on a phone (#337): each sits in ``table-responsive``."""
    owner = make_user(db_session, "Besitzer")
    account = create_account(db_session, "Verein", [owner])
    make_group(db_session, "orchester", "Orchester", account)
    book(db_session, account.id, QuotaMetric.STORAGE, 100)
    snapshot_all(db_session)
    log_in(client, owner, settings)

    page = client.get(f"/accounts/{account.id}").text

    assert page.count('<table class="table nw-usage">') >= 2
    assert page.count(
        '<div class="table-responsive">\n<table class="table nw-usage">'
    ) == page.count('<table class="table nw-usage">')


def test_a_stranger_cannot_read_the_statistics_of_an_account(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    account = create_account(db_session, "Verein", [make_user(db_session)])
    log_in(client, make_user(db_session), settings)

    assert client.get(f"/accounts/{account.id}/stats.csv").status_code == 404


def test_app_admin_overview(client: TestClient, settings: Settings, db_session: Session) -> None:
    group = fresh_group(db_session)
    make_score_set(db_session, group, "Nicht zu sehen")
    snapshot_all(db_session)
    log_in(client, make_user(db_session, is_admin=True), settings)

    page = client.get("/admin/stats").text

    assert "Statistik-Konto" in page and "Nicht zu sehen" not in page
    # Every table sits in a card with its title, no caption or loose headings (#744)
    assert '<section class="nw-card nw-stat-card"' in page
    assert "<caption>" not in page and '<h3 class="mt-4' not in page


def test_api_statistics(client: TestClient, settings: Settings, db_session: Session) -> None:
    from tests.api_helpers import FakeIdp, bearer, use_fake_idp

    group = fresh_group(db_session)
    owner = make_user(db_session)
    account = group.account
    account.owners.append(owner)
    add_member(db_session, group, owner, Role.EDITOR)
    count_download(db_session, group, None)
    db_session.commit()
    snapshot_all(db_session)
    idp = FakeIdp()
    use_fake_idp(client.app, settings, idp)
    headers = bearer(idp.token(sub=owner.oidc_subject, email=owner.email, groups=[]))

    one = client.get(f"/api/v1/g/{group.slug}/stats", headers=headers).json()
    everything = client.get(f"/api/v1/accounts/{account.id}/stats", headers=headers).json()

    assert one["snapshot_day"] == today().isoformat() and one["current"]["members"] == 1
    assert one["last_30_days"]["downloads"] == 1
    assert [g["slug"] for g in everything["groups"]] == [group.slug]
    assert "quota_storage" in everything["quota_history"]


@pytest.mark.parametrize("path", ["/api/v1/g/{slug}/stats"])
def test_api_statistics_need_the_group_admin_right(
    client: TestClient, settings: Settings, db_session: Session, path: str
) -> None:
    from tests.api_helpers import FakeIdp, bearer, use_fake_idp

    group = fresh_group(db_session)
    user = make_user(db_session)
    add_member(db_session, group, user)
    idp = FakeIdp()
    use_fake_idp(client.app, settings, idp)
    headers = bearer(idp.token(sub=user.oidc_subject, email=user.email, groups=[]))

    assert client.get(path.format(slug=group.slug), headers=headers).status_code == 403


def test_membership_keeps_only_a_date(db_session: Session) -> None:
    columns = {column.name: column for column in Membership.__table__.columns}

    assert str(columns["last_seen_on"].type) == "DATE"
    assert ACCOUNT_ROW.int == 0


# --- review findings


def test_compacting_twice_changes_nothing(db_session: Session) -> None:
    group = fresh_group(db_session)
    old = today() - timedelta(days=RETENTION_DAYS + 40)
    for offset in range(3):
        bump(
            db_session, group.account_id, group.id, "downloads", 2, day=old.replace(day=1 + offset)
        )
    db_session.commit()
    compact(db_session, today())
    db_session.commit()

    def rows():
        return sorted(
            (r.day, r.metric, r.value)
            for r in db_session.scalars(select(UsageDaily).where(UsageDaily.group_id == group.id))
        )

    first = rows()
    compact(db_session, today())
    db_session.commit()

    assert first == rows() == [(old.replace(day=1), "downloads", 6)]


def test_old_download_counters_are_dropped(db_session: Session) -> None:
    group = fresh_group(db_session)
    score_set = make_score_set(db_session, group, "Alt")
    db_session.add(
        DownloadDaily(
            group_id=group.id,
            score_set_id=score_set.id,
            day=today() - timedelta(days=400),
            count=5,
        )
    )
    db_session.commit()

    compact(db_session, today())

    assert db_session.scalars(select(DownloadDaily)).all() == []


def test_viewing_and_range_requests_are_no_downloads(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    group = fresh_group(db_session)
    user = make_user(db_session)
    add_member(db_session, group, user)
    score_set = make_score_set(db_session, group, "Ansicht")
    file = add_file(db_session, settings, score_set, pdf_bytes())
    log_in(client, user, settings)
    url = f"/g/{group.slug}/scores/{score_set.id}/files/{file.id}"

    client.get(url + "?disposition=inline")
    client.get(url, headers={"Range": "bytes=100-"})
    assert db_session.scalars(select(DownloadDaily)).all() == []

    client.get(url, headers={"Range": "bytes=0-99"})
    client.get(url)
    assert db_session.scalars(select(DownloadDaily.count)).all() == [2]


def test_a_missing_file_is_no_download(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    group = fresh_group(db_session)
    user = make_user(db_session)
    add_member(db_session, group, user)
    score_set = make_score_set(db_session, group, "Weg")
    file = add_file(db_session, settings, score_set, pdf_bytes())
    (settings.data_dir / str(group.id) / str(score_set.id) / file.stored_name).unlink()
    log_in(client, user, settings)

    assert client.get(f"/g/{group.slug}/scores/{score_set.id}/files/{file.id}").status_code == 404
    assert db_session.scalars(select(DownloadDaily)).all() == []


def test_reading_a_read_only_group_still_marks_the_member_seen(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    from tutti.models import AccountState

    group = fresh_group(db_session)
    group.account.state = AccountState.READ_ONLY
    user = make_user(db_session)
    membership = add_member(db_session, group, user)
    db_session.commit()
    log_in(client, user, settings)

    assert client.get(f"/g/{group.slug}").status_code == 200
    db_session.refresh(membership)

    assert membership.last_seen_on == today()


def test_the_statistics_never_leave_the_import_unfinished(
    db_session: Session, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tutti.modules.importer import service

    group = fresh_group(db_session)
    from tutti.models import ImportJob, ImportJobStatus

    job = ImportJob(
        group_id=group.id,
        filename="a.pdf",
        stored_name="a.pdf",
        sha256="0" * 64,
        size_bytes=1,
        page_count=1,
    )
    db_session.add(job)
    db_session.commit()
    monkeypatch.setattr(service, "process_job", lambda db, settings, job: None)

    def boom(db, job):
        raise RuntimeError("statistics broke")

    monkeypatch.setattr(service, "count_finished", boom)

    assert service.run_one(lambda: nullcontext(db_session), settings) is True
    db_session.refresh(job)

    assert job.status == ImportJobStatus.DONE


def test_account_views_write_numbers_like_the_group_page_in_both_languages() -> None:
    """Expects thousands separators, sizes and the per-area table in German and English (#744)."""
    from tutti.i18n import reset_language, set_language
    from tutti.stats.page import build_account_views
    from tutti.stats.read import AccountRow, FigureValue, ModuleFigures

    section = ModuleFigures(
        "inventar",
        "Inventar",
        [
            FigureValue("inventar.items_total", "Gegenstände", 13000, False),
            FigureValue("inventar.items_a", "x", 4630, False, "Instrumente", "Gegenstände"),
            FigureValue("inventar.value_a", "y", 1500, False, "Instrumente", "Anschaffung (€)"),
        ],
    )
    row = AccountRow(
        "Verein",
        2,
        {"members": 1234, "sets_complete": 4000, "sets_missing": 630},
        {"quota_storage": 1342177280},
        [section],
    )

    token = set_language("de")
    try:
        (german,) = build_account_views([row])
    finally:
        reset_language(token)
    token = set_language("en")
    try:
        (english,) = build_account_views([row])
    finally:
        reset_language(token)

    assert (german.members, german.sets, german.storage) == ("1.234", "4.630", "1,25 GB")
    assert german.modules[0].rows == [("Gegenstände", "13.000")]
    table = german.modules[0].table
    assert table is not None and table.rows == [("Instrumente", ["4.630", "1.500"])]
    assert (english.members, english.storage) == ("1,234", "1.25 GB")
    assert english.modules[0].rows == [("Gegenstände", "13,000")]


def test_app_admin_overview_formats_and_aligns_numbers(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    """Expects the overview to use the stat table with right-aligned, formatted values (#744)."""
    group = fresh_group(db_session)
    make_score_set(db_session, group, "Nicht zu sehen")
    snapshot_all(db_session)
    log_in(client, make_user(db_session, is_admin=True), settings)

    page = client.get("/admin/stats").text

    assert 'class="table nw-stat-table"' in page and "nw-usage" not in page
