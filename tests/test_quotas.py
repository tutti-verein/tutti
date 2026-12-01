# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for quotas: counters, limits, enforcement, profiles and reconciliation."""

import io
import uuid
from datetime import date

import pytest
from fastapi.testclient import TestClient
from pypdf import PdfWriter
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from tests.factories import add_member, make_group, make_score_set, make_user
from tests.helpers import log_in
from tests.test_accounts import add_file
from tutti.config import Settings
from tutti.filestore import file_store
from tutti.groups.accounts import create_account
from tutti.groups.membership import add_member as take_in
from tutti.groups.role_admin import Actor
from tutti.groups.roles import standard_role
from tutti.models import (
    Account,
    Group,
    ImportJob,
    QuotaMetric,
    QuotaProfile,
    Role,
    ScoreFile,
    UsageEvent,
)
from tutti.quotas.entitlements import ProfileEntitlements, UnlimitedEntitlements
from tutti.quotas.reconcile import reconcile_all, refresh_storage
from tutti.quotas.usage import (
    QuotaExceededError,
    book,
    current,
    ensure_room,
    period_for,
    remaining,
    usage_of,
)


def pdf_bytes(extra: int = 0) -> bytes:
    """Builds a PDF, optionally padded so that two files differ.

    :param extra: Number of extra pages.
    :return: File content.
    """
    writer = PdfWriter()
    for _ in range(1 + extra):
        writer.add_blank_page(200, 200)
    buffer = io.BytesIO()
    writer.write(buffer)
    return buffer.getvalue()


@pytest.fixture
def limited(settings: Settings) -> Settings:
    """Settings with the limits switched on.

    :param settings: Test settings.
    :return: Copy with ``QUOTAS_ENABLED``.
    """
    return settings.model_copy(update={"quotas_enabled": True})


def fresh_group(db: Session, slug: str = "frisch"):
    """Creates a group in an account of its own.

    The default account is shared by all tests of a worker and other tests (the import worker)
    commit bookings on it, so exact counter values are asserted on a fresh account.

    :param db: Database session of the test.
    :param slug: Slug of the group.
    :return: The group.
    """
    account = create_account(db, "Frisch", [make_user(db)])
    db.commit()
    return make_group(db, slug, account=account)


def account_with(db: Session, **limits: int | None) -> Account:
    """Creates an account whose profile carries the given limits.

    :param db: Database session of the test.
    :param limits: Profile fields such as ``max_storage_bytes``.
    :return: The account.
    """
    profile = QuotaProfile(name=f"Profil {uuid.uuid4()}", **limits)
    db.add(profile)
    account = create_account(db, "Konto", [make_user(db)])
    account.quota_profile_id = profile.id
    db.commit()
    return account


# --- counters


def test_a_stored_file_is_booked_and_a_deleted_one_is_given_back(
    db_session: Session, settings: Settings
) -> None:
    group = fresh_group(db_session)
    score_set = make_score_set(db_session, group)
    content = pdf_bytes()

    file = add_file(db_session, settings, score_set, content)
    assert current(db_session, group.account_id, QuotaMetric.STORAGE) == len(content)

    db_session.delete(file)
    db_session.commit()
    assert current(db_session, group.account_id, QuotaMetric.STORAGE) == 0
    events = db_session.scalars(
        select(UsageEvent.delta)
        .where(UsageEvent.account_id == group.account_id)
        .order_by(UsageEvent.at)
    ).all()
    assert events == [len(content), -len(content)]


def test_deleting_a_score_set_gives_all_its_files_back(
    db_session: Session, settings: Settings
) -> None:
    group = fresh_group(db_session)
    score_set = make_score_set(db_session, group)
    add_file(db_session, settings, score_set, pdf_bytes())

    db_session.delete(score_set)
    db_session.commit()

    assert current(db_session, group.account_id, QuotaMetric.STORAGE) == 0


def test_import_job_counts_storage_and_pages_until_it_is_gone(db_session: Session) -> None:
    group = fresh_group(db_session)
    job = ImportJob(
        group_id=group.id,
        filename="a.pdf",
        stored_name="a.pdf",
        sha256="0" * 64,
        size_bytes=500,
        page_count=7,
    )
    db_session.add(job)
    db_session.commit()
    assert current(db_session, group.account_id, QuotaMetric.STORAGE) == 500
    assert current(db_session, group.account_id, QuotaMetric.IMPORT_PAGES) == 7

    db_session.delete(job)
    db_session.commit()
    assert current(db_session, group.account_id, QuotaMetric.STORAGE) == 0
    assert current(db_session, group.account_id, QuotaMetric.IMPORT_PAGES) == 7


def test_monthly_counters_have_a_row_per_month() -> None:
    assert period_for(QuotaMetric.IMPORT_PAGES, date(2026, 11, 13)) == date(2026, 11, 1)
    assert period_for(QuotaMetric.STORAGE, date(2026, 11, 13)) == date(1970, 1, 1)


def test_members_and_groups_are_counted_from_the_tables(db_session: Session) -> None:
    account = create_account(db_session, "Verein", [make_user(db_session)])
    first = make_group(db_session, "eins", account=account)
    second = make_group(db_session, "zwei", account=account)
    person = make_user(db_session)
    add_member(db_session, first, person)
    add_member(db_session, second, person)
    add_member(db_session, second, make_user(db_session))

    assert current(db_session, account.id, QuotaMetric.GROUPS) == 2
    assert current(db_session, account.id, QuotaMetric.MEMBERS) == 2


# --- limits


def test_without_the_switch_nothing_is_limited(db_session: Session, settings: Settings) -> None:
    account = account_with(db_session, max_storage_bytes=1)
    book(db_session, account.id, QuotaMetric.STORAGE, 100)

    ensure_room(db_session, settings, account.id, QuotaMetric.STORAGE)

    assert (
        UnlimitedEntitlements().limits_for(db_session, account.id).limit(QuotaMetric.STORAGE)
        is None
    )


def test_profile_limits_and_account_overrides(db_session: Session, limited: Settings) -> None:
    account = account_with(db_session, max_storage_bytes=1000, max_members=5)
    account.quota_overrides = {"storage": 2000}
    db_session.commit()

    limits = ProfileEntitlements().limits_for(db_session, account.id)

    assert limits.limit(QuotaMetric.STORAGE) == 2000
    assert limits.limit(QuotaMetric.MEMBERS) == 5
    assert limits.limit(QuotaMetric.GROUPS) is None


def test_a_full_counter_refuses_but_a_crossing_action_is_still_accepted(
    db_session: Session, limited: Settings
) -> None:
    account = account_with(db_session, max_storage_bytes=1000)
    book(db_session, account.id, QuotaMetric.STORAGE, 900)

    ensure_room(db_session, limited, account.id, QuotaMetric.STORAGE)  # 90 percent: still room
    book(db_session, account.id, QuotaMetric.STORAGE, 500)  # courtesy: this one crosses the limit

    with pytest.raises(QuotaExceededError) as error:
        ensure_room(db_session, limited, account.id, QuotaMetric.STORAGE)
    assert (error.value.limit, error.value.used) == (1000, 1400)


def test_levels_warn_at_eighty_percent(db_session: Session, limited: Settings) -> None:
    account = account_with(db_session, max_storage_bytes=1000)

    def level() -> str:
        return next(
            line.level
            for line in usage_of(db_session, limited, account.id)
            if line.metric == QuotaMetric.STORAGE
        )

    assert level() == "ok"
    book(db_session, account.id, QuotaMetric.STORAGE, 800)
    assert level() == "warning"
    book(db_session, account.id, QuotaMetric.STORAGE, 200)
    assert level() == "full"


def test_remaining_vision_pages(db_session: Session, limited: Settings, settings: Settings) -> None:
    account = account_with(db_session, max_vision_pages_month=10)
    book(db_session, account.id, QuotaMetric.VISION_PAGES, 4)

    assert remaining(db_session, limited, account.id, QuotaMetric.VISION_PAGES) == 6
    assert remaining(db_session, settings, account.id, QuotaMetric.VISION_PAGES) is None


# --- enforcement in web and API


def upload(client: TestClient, group_slug: str, score_set_id, content: bytes):
    """Uploads a PDF to a score set through the web form.

    :param client: Logged-in test client.
    :param group_slug: Slug of the group.
    :param score_set_id: Score set to upload to.
    :param content: PDF bytes.
    :return: The response.
    """
    return client.post(
        f"/g/{group_slug}/scores/{score_set_id}/files",
        files={"file": ("stimme.pdf", content, "application/pdf")},
        follow_redirects=False,
    )


def editor_client(client, settings, db, group) -> None:
    """Logs in an editor of a group.

    :param client: Test client.
    :param settings: Settings of the app.
    :param db: Database session of the test.
    :param group: Group to join.
    """
    user = make_user(db)
    add_member(db, group, user, Role.EDITOR)
    log_in(client, user, settings)


def test_upload_is_refused_when_the_storage_is_full(
    client: TestClient, app, settings: Settings, db_session: Session
) -> None:
    app.state.settings = settings.model_copy(update={"quotas_enabled": True})
    account = account_with(db_session, max_storage_bytes=10)
    group = make_group(db_session, "voll", account=account)
    score_set = make_score_set(db_session, group)
    editor_client(client, app.state.settings, db_session, group)

    first = upload(client, "voll", score_set.id, pdf_bytes())  # crosses the limit: accepted
    second = upload(client, "voll", score_set.id, pdf_bytes(extra=1))

    assert first.status_code == 303
    assert second.status_code == 409 and "Speicher" in second.text
    assert len(db_session.scalars(select(ScoreFile)).all()) == 1


def test_upload_without_the_switch_is_never_refused(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    account = account_with(db_session, max_storage_bytes=10)
    group = make_group(db_session, "frei", account=account)
    score_set = make_score_set(db_session, group)
    editor_client(client, settings, db_session, group)

    assert upload(client, "frei", score_set.id, pdf_bytes()).status_code == 303
    assert upload(client, "frei", score_set.id, pdf_bytes(extra=1)).status_code == 303


def test_api_answers_409_with_its_own_error_code(
    client: TestClient, app, settings: Settings, db_session: Session
) -> None:
    from tests.api_helpers import FakeIdp, bearer, use_fake_idp

    app.state.settings = settings.model_copy(update={"quotas_enabled": True})
    account = account_with(db_session, max_storage_bytes=10)
    group = make_group(db_session, "voll", account=account)
    score_set = make_score_set(db_session, group)
    book(db_session, account.id, QuotaMetric.STORAGE, 10)
    idp = FakeIdp()
    use_fake_idp(app, app.state.settings, idp)
    user = make_user(db_session)
    add_member(db_session, group, user, Role.EDITOR)
    headers = bearer(idp.token(sub=user.oidc_subject, email=user.email, groups=[]))

    response = client.post(
        f"/api/v1/g/voll/scores/{score_set.id}/files",
        headers=headers,
        files={"file": ("stimme.pdf", pdf_bytes(), "application/pdf")},
    )

    detail = response.json()["detail"]
    assert response.status_code == 409
    assert detail["code"] == "quota_exceeded" and detail["metric"] == "storage"
    assert (detail["limit"], detail["used"]) == (10, 10)


def test_import_upload_is_refused_when_the_pages_are_used_up(
    client: TestClient, app, settings: Settings, db_session: Session
) -> None:
    app.state.settings = settings.model_copy(update={"quotas_enabled": True})
    account = account_with(db_session, max_import_pages_month=1)
    group = make_group(db_session, "import", account=account)
    group.enabled_modules = ["noten", "import"]
    db_session.commit()
    editor_client(client, app.state.settings, db_session, group)

    def send(content: bytes):
        return client.post(
            "/g/import/admin/imports",
            files={"files": ("satz.pdf", content, "application/pdf")},
            follow_redirects=False,
        )

    first = send(pdf_bytes())
    second = send(pdf_bytes(extra=1))

    assert first.status_code == 303
    assert second.status_code == 409 and "Importseiten" in second.text


def test_groups_limit_blocks_a_new_group(
    client: TestClient, app, settings: Settings, db_session: Session
) -> None:
    app.state.settings = settings.model_copy(update={"quotas_enabled": True})
    account = account_with(db_session, max_groups=1)
    make_group(db_session, "erste", account=account)
    log_in(client, make_user(db_session, is_admin=True), app.state.settings)

    response = client.post("/admin/groups", data={"name": "Zweite", "account": str(account.id)})

    assert response.status_code == 400 and "Höchstzahl an Gruppen" in response.text


def test_member_limit_blocks_taking_in_but_not_members(
    db_session: Session, limited: Settings
) -> None:
    account = account_with(db_session, max_members=2)
    group = make_group(db_session, "klein", account=account)
    owner = make_user(db_session)
    add_member(db_session, group, owner, Role.EDITOR)
    add_member(db_session, group, make_user(db_session))
    role = standard_role(db_session, group.id, Role.MEMBER)

    with pytest.raises(QuotaExceededError):
        take_in(db_session, group, make_user(db_session), [role], Actor.of(owner), limited)
    assert current(db_session, account.id, QuotaMetric.MEMBERS) == 2


def test_a_person_of_the_account_may_join_another_group_when_full(
    db_session: Session, limited: Settings
) -> None:
    account = account_with(db_session, max_members=1)
    first = make_group(db_session, "eins", account=account)
    second = make_group(db_session, "zwei", account=account)
    person = make_user(db_session)
    add_member(db_session, first, person)
    role = standard_role(db_session, second.id, Role.MEMBER)

    membership = take_in(db_session, second, person, [role], Actor.of(person), limited)

    assert membership.group_id == second.id


def test_profile_modules_limit_what_a_group_can_switch_on(
    client: TestClient, app, settings: Settings, db_session: Session
) -> None:
    app.state.settings = settings.model_copy(update={"quotas_enabled": True})
    account = account_with(db_session, max_groups=5)
    profile = db_session.get(QuotaProfile, account.quota_profile_id)
    profile.modules = ["noten"]
    group = make_group(db_session, "module", account=account)
    db_session.commit()
    editor_client(client, app.state.settings, db_session, group)

    client.post("/g/module/admin/settings/modules", data={"modules": ["noten", "import"]})
    db_session.refresh(group)

    assert group.enabled_modules == ["noten"]


# --- reconciliation


def test_reconciliation_corrects_a_drifted_counter(db_session: Session, settings: Settings) -> None:
    group = fresh_group(db_session)
    score_set = make_score_set(db_session, group)
    content = pdf_bytes()
    add_file(db_session, settings, score_set, content)
    book(db_session, group.account_id, QuotaMetric.STORAGE, 12345, ref="drift")

    reconcile_all(db_session, file_store(settings))

    assert current(db_session, group.account_id, QuotaMetric.STORAGE) == len(content)
    last = db_session.scalars(
        select(UsageEvent)
        .where(UsageEvent.account_id == group.account_id)
        .order_by(UsageEvent.at.desc())
    ).first()
    assert last.ref == "reconcile" and last.delta == -12345


def test_logo_and_font_count_towards_the_storage(db_session: Session, settings: Settings) -> None:
    group = fresh_group(db_session)
    directory = settings.data_dir / str(group.id)
    directory.mkdir(parents=True)
    (directory / "logo.png").write_bytes(b"x" * 300)
    group.logo_path = "logo.png"
    db_session.commit()

    difference = refresh_storage(db_session, file_store(settings), group.account_id)

    assert difference == 300
    assert current(db_session, group.account_id, QuotaMetric.STORAGE) == 300


# --- administration and display


def test_app_admin_maintains_profiles_and_assigns_them(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    owner = make_user(db_session)
    account = create_account(db_session, "Verein", [owner])
    db_session.commit()
    log_in(client, make_user(db_session, is_admin=True), settings)

    created = client.post(
        "/admin/quotas",
        data={"name": "Verein klein", "storage": "1,5", "members": "60", "modules": ["noten"]},
        follow_redirects=False,
    )
    profile = db_session.scalar(select(QuotaProfile).where(QuotaProfile.name == "Verein klein"))
    assert profile.max_storage_bytes == int(1.5 * 1024**3) and profile.max_members == 60
    assert profile.modules == ["noten"]
    client.post(
        f"/admin/accounts/{account.id}/quota",
        data={"profile": str(profile.id), "override_members": "80"},
    )
    db_session.refresh(account)
    listing = client.get("/admin/quotas").text
    client.post(f"/admin/quotas/{profile.id}", data={"name": "Verein klein", "groups": "3"})
    db_session.refresh(profile)
    client.post(f"/admin/quotas/{profile.id}/delete")
    db_session.refresh(account)

    assert created.status_code == 303
    assert "Verein klein" in listing
    assert profile.max_groups == 3 and profile.max_members is None
    assert account.quota_profile_id is None and account.quota_overrides == {"members": 80}


def test_group_admin_and_owner_see_the_usage_and_a_warning(
    client: TestClient, app, settings: Settings, db_session: Session
) -> None:
    app.state.settings = settings.model_copy(update={"quotas_enabled": True})
    account = account_with(db_session, max_storage_bytes=1000)
    group = make_group(db_session, "knapp", account=account)
    book(db_session, account.id, QuotaMetric.STORAGE, 900)
    editor_client(client, app.state.settings, db_session, group)

    overview = client.get("/g/knapp").text
    page = client.get("/g/knapp/admin/usage").text

    assert "Kontingent des Kontos wird knapp" in overview and "90 %" in overview
    assert "Speicher" in page and "90 %" in page


def test_plain_members_see_no_warning_and_no_usage_page(
    client: TestClient, app, settings: Settings, db_session: Session
) -> None:
    app.state.settings = settings.model_copy(update={"quotas_enabled": True})
    account = account_with(db_session, max_storage_bytes=1000)
    group = make_group(db_session, "knapp", account=account)
    book(db_session, account.id, QuotaMetric.STORAGE, 900)
    user = make_user(db_session)
    add_member(db_session, group, user)
    log_in(client, user, app.state.settings)

    assert "wird knapp" not in client.get("/g/knapp").text
    assert client.get("/g/knapp/admin/usage").status_code == 403


def test_api_reports_the_usage(
    client: TestClient, app, settings: Settings, db_session: Session
) -> None:
    from tests.api_helpers import FakeIdp, bearer, use_fake_idp

    app.state.settings = settings.model_copy(update={"quotas_enabled": True})
    account = account_with(db_session, max_storage_bytes=1000)
    group = make_group(db_session, "knapp", account=account)
    book(db_session, account.id, QuotaMetric.STORAGE, 850)
    idp = FakeIdp()
    use_fake_idp(app, app.state.settings, idp)
    user = make_user(db_session)
    add_member(db_session, group, user, Role.EDITOR)
    headers = bearer(idp.token(sub=user.oidc_subject, email=user.email, groups=[]))

    body = client.get("/api/v1/g/knapp/usage", headers=headers).json()
    storage = next(line for line in body if line["metric"] == "storage")

    assert storage == {
        "metric": "storage",
        "used": 850,
        "limit": 1000,
        "percent": 85,
        "level": "warning",
    }


# --- review findings


@pytest.mark.parametrize("value", ["abc", "-5", "nan", "inf", "99999999999999999999"])
def test_invalid_limits_are_refused_instead_of_switching_a_limit_off(
    client: TestClient, settings: Settings, db_session: Session, value: str
) -> None:
    log_in(client, make_user(db_session, is_admin=True), settings)

    response = client.post("/admin/quotas", data={"name": "Kaputt", "members": value})

    assert response.status_code == 400
    assert db_session.scalar(select(QuotaProfile).where(QuotaProfile.name == "Kaputt")) is None


def test_an_invalid_override_leaves_the_account_unchanged(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    account = account_with(db_session, max_members=5)
    account.quota_overrides = {"members": 7}
    db_session.commit()
    log_in(client, make_user(db_session, is_admin=True), settings)

    client.post(f"/admin/accounts/{account.id}/quota", data={"override_members": "zwölf"})
    db_session.refresh(account)

    assert account.quota_overrides == {"members": 7}


def test_a_bad_value_on_edit_leaves_the_profile_unchanged(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    profile = QuotaProfile(name="Heil", max_members=5)
    db_session.add(profile)
    db_session.commit()
    log_in(client, make_user(db_session, is_admin=True), settings)

    response = client.post(f"/admin/quotas/{profile.id}", data={"name": "Neu", "members": "viele"})
    db_session.refresh(profile)

    assert response.status_code == 400 and (profile.name, profile.max_members) == ("Heil", 5)


def test_a_rolled_back_upload_is_not_booked(db_session: Session, settings: Settings) -> None:
    group = fresh_group(db_session)
    score_set = make_score_set(db_session, group)
    content = pdf_bytes()
    file = ScoreFile(
        score_set_id=score_set.id,
        role="other",
        stored_name="x.pdf",
        sha256="1" * 64,
        size_bytes=len(content),
        page_count=1,
    )
    db_session.add(file)
    db_session.flush()
    assert current(db_session, group.account_id, QuotaMetric.STORAGE) == len(content)

    db_session.rollback()

    assert current(db_session, group.account_id, QuotaMetric.STORAGE) == 0


def test_reconciliation_after_the_database_removed_a_group(
    db_session: Session, settings: Settings
) -> None:
    group = fresh_group(db_session)
    score_set = make_score_set(db_session, group)
    add_file(db_session, settings, score_set, pdf_bytes())
    account_id = group.account_id
    assert current(db_session, account_id, QuotaMetric.STORAGE) > 0

    # A delete by the database fires no mapper event, the counter keeps the old value
    db_session.execute(delete(Group).where(Group.id == group.id))
    db_session.commit()
    assert current(db_session, account_id, QuotaMetric.STORAGE) > 0
    reconcile_all(db_session, file_store(settings))

    assert current(db_session, account_id, QuotaMetric.STORAGE) == 0


def test_a_failing_account_does_not_stop_the_others(
    db_session: Session, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tutti.quotas import reconcile

    broken = fresh_group(db_session, "kaputt")
    fine = fresh_group(db_session, "heil")
    add_file(db_session, settings, make_score_set(db_session, fine), pdf_bytes())
    book(db_session, fine.account_id, QuotaMetric.STORAGE, 777)
    real = reconcile.refresh_storage

    def flaky(db, data_dir, account_id):
        if account_id == broken.account_id:
            raise RuntimeError("boom")
        return real(db, data_dir, account_id)

    monkeypatch.setattr(reconcile, "refresh_storage", flaky)

    reconcile_all(db_session, file_store(settings))

    assert current(db_session, fine.account_id, QuotaMetric.STORAGE) == len(pdf_bytes())


def test_locking_a_counter_makes_the_row_without_a_booking(db_session: Session) -> None:
    from tutti.quotas.usage import lock_counter

    group = fresh_group(db_session)

    lock_counter(db_session, group.account_id, QuotaMetric.IMPORT_PAGES)

    assert (
        db_session.scalars(
            select(UsageEvent).where(UsageEvent.account_id == group.account_id)
        ).all()
        == []
    )
