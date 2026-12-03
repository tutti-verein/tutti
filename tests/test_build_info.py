# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the build information: parsing, links, changelog modal and general admin page."""

import json
import os
import re
import shutil
import subprocess
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from tests.factories import add_member, make_group, make_user
from tests.helpers import log_in
from tutti.build_info import (
    DEVELOPMENT_VERSION,
    RELEASE_STAGE,
    BuildInfo,
    Change,
    build_info,
    changelog_url,
    commit_url,
    license_url,
    parse_build_info,
)
from tutti.config import Settings
from tutti.models import Role
from tutti.templating import templates

SOURCE = "https://example.org/tutti"
SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "build_info.sh"
SEP = "\x1f"
BUILD_INFO_SOURCE = Path(__file__).resolve().parent.parent / "src" / "tutti" / "build_info.py"
requires_jq = pytest.mark.skipif(shutil.which("jq") is None, reason="jq is not installed")


@pytest.fixture(autouse=True)
def clear_build_info_cache() -> Iterator[None]:
    """Empties the ``lru_cache`` of ``build_info`` before and after each test.

    :return: Nothing, the fixture only wraps the test.
    """
    build_info.cache_clear()
    yield
    build_info.cache_clear()


@pytest.fixture
def fake_info(monkeypatch: pytest.MonkeyPatch) -> BuildInfo:
    """Makes the templates and the general page show a release with two changes.

    :param monkeypatch: Pytest's monkeypatch fixture.
    :return: The fake build information in use.
    """
    info = BuildInfo(
        version="2026.11.3",
        revision="abcdef1234567890",
        created="2026-11-20T10:00:00Z",
        previous_tag="2026.11.2",
        changes=(Change("Add setlist export", "aaa1111"), Change("Fix login loop", "bbb2222")),
    )
    monkeypatch.setitem(templates.env.globals, "build_info", lambda: info)
    monkeypatch.setattr("tutti.admin.app_routes.build_info", lambda: info)
    return info


def logged_in_member(client: TestClient, settings: Settings, db: Session, *, admin: bool = False):
    """Creates a group with one member and logs the client in as them.

    :param client: Test client to log in.
    :param settings: Settings of the app under test.
    :param db: Database session of the test.
    :param admin: Whether the user is an app admin.
    :return: The user.
    """
    group = make_group(db, "beispiel")
    user = make_user(db, is_admin=admin)
    add_member(db, group, user, Role.MEMBER)
    log_in(client, user, settings)
    return user


# --- parse_build_info -------------------------------------------------------------------------


def test_parse_build_info_reads_all_fields() -> None:
    """A complete document yields every field and the changes in order."""
    info = parse_build_info(
        {
            "version": " 2026.11.3 ",
            "revision": "abc",
            "created": "2026-11-20T10:00:00Z",
            "previous_tag": "2026.11.2",
            "changes": [{"subject": "One", "commit": "a1"}, {"subject": "Two", "commit": "b2"}],
        }
    )

    assert info.version == "2026.11.3"
    assert info.revision == "abc"
    assert info.created == "2026-11-20T10:00:00Z"
    assert info.previous_tag == "2026.11.2"
    assert info.changes == (Change("One", "a1"), Change("Two", "b2"))


@pytest.mark.parametrize("raw", [None, [], "text", 5])
def test_parse_build_info_ignores_non_dict(raw: object) -> None:
    """Anything but a dict gives an empty build information."""
    assert parse_build_info(raw) == BuildInfo()


def test_parse_build_info_drops_malformed_changes() -> None:
    """Non-dict entries and empty subjects are skipped, a missing commit becomes empty."""
    info = parse_build_info(
        {
            "version": 5,
            "changes": [
                "text",
                3,
                {"subject": "  ", "commit": "x"},
                {"commit": "y"},
                {"subject": "Keep"},
            ],
        }
    )

    assert info.version == ""
    assert info.changes == (Change("Keep", ""),)


# --- build_info(path) -------------------------------------------------------------------------


def test_build_info_reads_file(tmp_path: Path) -> None:
    """The build information is read from the given JSON file."""
    path = tmp_path / "build_info.json"
    path.write_text(json.dumps({"version": "2026.11.3"}), encoding="utf-8")

    assert build_info(path).version == "2026.11.3"


def test_build_info_missing_file_is_development_build(tmp_path: Path) -> None:
    """Without the file the build is empty and labelled as development state."""
    info = build_info(tmp_path / "missing.json")

    assert info == BuildInfo()
    assert info.label == DEVELOPMENT_VERSION == "Entwicklungsstand"


def test_build_info_broken_json_gives_empty_info(tmp_path: Path) -> None:
    """Broken JSON does not raise, the result is empty."""
    path = tmp_path / "build_info.json"
    path.write_text("{not json", encoding="utf-8")

    assert build_info(path) == BuildInfo()


# --- is_release and URLs ----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("version", "expected"),
    [("2026.11.3", True), ("develop-abc1234", False), ("", False)],
)
def test_is_release(version: str, expected: bool) -> None:
    """Only versions in the release scheme count as releases."""
    assert BuildInfo(version=version).is_release is expected


def test_changelog_url_for_release() -> None:
    """A release links to its release page."""
    assert (
        changelog_url(SOURCE, BuildInfo(version="2026.11.3")) == f"{SOURCE}/releases/tag/2026.11.3"
    )


def test_changelog_url_for_develop_lists_releases() -> None:
    """A develop build links to the list of releases."""
    assert changelog_url(SOURCE, BuildInfo(version="develop-abc1234")) == f"{SOURCE}/releases"


def test_changelog_url_without_source_url_is_none() -> None:
    """Without a source URL there is no link."""
    assert changelog_url("", BuildInfo(version="2026.11.3")) is None


def test_urls_strip_trailing_slash() -> None:
    """A trailing slash of the source URL does not double up in the links."""
    assert (
        changelog_url(SOURCE + "/", BuildInfo(version="2026.11.3"))
        == f"{SOURCE}/releases/tag/2026.11.3"
    )
    assert commit_url(SOURCE + "/", "abc") == f"{SOURCE}/commit/abc"
    assert license_url(SOURCE + "/") == f"{SOURCE}/src/branch/main/LICENSE"


def test_license_url_on_github_uses_its_file_path() -> None:
    """GitHub names files below ``blob``, not ``src/branch`` like Forgejo (#301)."""
    source = "https://github.com/beispiel/tutti"

    assert license_url(source) == f"{source}/blob/main/LICENSE"
    assert commit_url(source, "abc1234") == f"{source}/commit/abc1234"


def test_commit_and_license_url_missing_parts_are_none() -> None:
    """No source URL or no hash means no link."""
    assert commit_url("", "abc") is None
    assert commit_url(SOURCE, "") is None
    assert license_url("") is None


# --- Interface --------------------------------------------------------------------------------


def test_sidebar_shows_version_and_changelog_modal(
    client: TestClient, settings: Settings, db_session: Session, fake_info: BuildInfo
) -> None:
    """The sidebar shows the version as modal button and the modal lists both changes with links."""
    logged_in_member(client, settings, db_session)

    page = client.get("/g/beispiel").text

    assert re.search(r'<button[^>]*data-bs-target="#nw-changelog"[^>]*>', page)
    assert "2026.11.3" in page
    modal = page[page.index('id="nw-changelog"') :]
    assert "Add setlist export" in modal
    assert "Fix login loop" in modal
    assert f'href="{SOURCE}/commit/aaa1111"' in modal
    assert f'href="{SOURCE}/commit/bbb2222"' in modal
    assert "Vollständiger Changelog" in modal
    assert f'href="{SOURCE}/releases/tag/2026.11.3"' in modal
    assert "AGPL-3.0-or-later" in modal
    assert f'href="{SOURCE}"' in modal


# --- Release stage ----------------------------------------------------------------------------


def test_release_stage_line_matches_what_the_release_workflow_reads() -> None:
    """Exactly one line has the shape the workflow's ``sed`` expects, with the constant's value."""
    lines = BUILD_INFO_SOURCE.read_text(encoding="utf-8").splitlines()
    matches = [m for line in lines if (m := re.fullmatch(r'RELEASE_STAGE = "(.*)"', line))]

    assert len(matches) == 1
    assert matches[0].group(1) == RELEASE_STAGE


def test_sidebar_shows_release_stage_badge(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    fake_info: BuildInfo,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The version button (also in its title) and the changelog modal show the stage badge."""
    # Fixed here, so the test does not depend on the current stage in build_info.py
    monkeypatch.setitem(templates.env.globals, "release_stage", "Alpha")
    logged_in_member(client, settings, db_session)

    page = client.get("/g/beispiel").text

    button = re.search(r'<button[^>]*class="nw-side-version"[^>]*>.*?</button>', page, re.S)
    assert button is not None
    assert '<span class="nw-stage-badge">Alpha</span>' in button.group(0)
    assert "(Alpha)" in button.group(0)
    modal = page[page.index('id="nw-changelog"') :]
    assert '<span class="nw-stage-badge">Alpha</span>' in modal


def test_empty_release_stage_hides_badge_and_title_suffix(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    fake_info: BuildInfo,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """With an empty stage neither the badge nor the "(Alpha)" suffix is rendered anywhere."""
    monkeypatch.setitem(templates.env.globals, "release_stage", "")
    logged_in_member(client, settings, db_session)

    page = client.get("/g/beispiel").text

    assert "nw-side-version" in page
    assert "Alpha" not in page
    assert '<span class="nw-stage-badge"' not in page


def test_commit_subject_html_is_escaped_in_modal_and_general_page(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A commit subject containing HTML is shown escaped, never as raw markup."""
    info = BuildInfo(version="2026.11.3", changes=(Change("<b>x</b> & y", "abc1234"),))
    monkeypatch.setitem(templates.env.globals, "build_info", lambda: info)
    monkeypatch.setattr("tutti.admin.app_routes.build_info", lambda: info)
    logged_in_member(client, settings, db_session, admin=True)

    group_page = client.get("/g/beispiel").text
    modal = group_page[group_page.index('id="nw-changelog"') :]
    general_page = client.get("/admin/general").text

    for page in (modal, general_page):
        assert "&lt;b&gt;x&lt;/b&gt; &amp; y" in page
        assert "<b>x</b>" not in page


def test_changelog_modal_without_source_url_shows_license_without_links(
    client: TestClient, settings: Settings, db_session: Session, fake_info: BuildInfo
) -> None:
    """Without a source URL the modal names the licence but shows no links at all."""
    settings.source_url = ""
    logged_in_member(client, settings, db_session)

    page = client.get("/g/beispiel").text
    modal = page[page.index('id="nw-changelog"') :]

    assert "AGPL-3.0-or-later" in modal
    assert "Vollständiger Changelog" not in modal
    assert 'href=""' not in modal
    assert "Quellcode" not in modal


def test_changelog_modal_without_changes_says_so(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A build without changes shows the note that no changelog exists."""
    monkeypatch.setitem(templates.env.globals, "build_info", lambda: BuildInfo(version="2026.11.3"))
    logged_in_member(client, settings, db_session)

    page = client.get("/g/beispiel").text

    assert "Für diesen Stand liegt kein Changelog vor." in page


def test_pages_have_no_footer(
    client: TestClient, settings: Settings, db_session: Session, fake_info: BuildInfo
) -> None:
    """Signed-in pages carry no footer."""
    logged_in_member(client, settings, db_session)

    page = client.get("/g/beispiel").text

    assert "nw-footer" not in page
    assert "<footer" not in page


def test_logged_out_page_has_neither_footer_nor_modal(client: TestClient) -> None:
    """The page after logging out shows neither footer nor changelog modal."""
    response = client.get("/auth/logged-out")

    assert response.status_code == 200
    assert "nw-footer" not in response.text
    assert "<footer" not in response.text
    assert "nw-changelog" not in response.text


# --- /admin/general ---------------------------------------------------------------------------


def test_admin_general_shows_installation_and_version(
    client: TestClient, settings: Settings, db_session: Session, fake_info: BuildInfo
) -> None:
    """The app admin sees version, instance name, provider, source code and licence links."""
    logged_in_member(client, settings, db_session, admin=True)

    response = client.get("/admin/general")

    assert response.status_code == 200
    page = response.text
    assert "2026.11.3" in page
    assert settings.instance_name in page
    assert "PocketID" in page
    assert "Add setlist export" in page
    assert f'href="{SOURCE}"' in page
    assert f'href="{SOURCE}/src/branch/main/LICENSE"' in page


def test_admin_general_without_source_url_points_to_variable(
    client: TestClient, settings: Settings, db_session: Session, fake_info: BuildInfo
) -> None:
    """Without a source URL the page names the variable SOURCE_URL."""
    settings.source_url = ""
    logged_in_member(client, settings, db_session, admin=True)

    page = client.get("/admin/general").text

    assert "SOURCE_URL" in page
    assert "Lizenztext" not in page


def test_admin_general_is_closed_to_non_admins(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    """A user who is no app admin is turned away like from the other /admin pages."""
    logged_in_member(client, settings, db_session)

    assert client.get("/admin/general").status_code == 403
    assert client.get("/admin/groups").status_code == 403


def test_app_admin_sidebar_lists_general_first(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    """The sections of the app administration start with Allgemein, below the way back (#475)."""
    logged_in_member(client, settings, db_session, admin=True)

    page = client.get("/admin/general").text
    nav = page[page.index('aria-label="App-Verwaltung"') :]
    sections = nav[nav.index("nw-side-heading") :]
    first = re.search(r'<a href="([^"]+)" title="([^"]+)"', sections)

    assert first is not None
    assert first.group(1) == "/admin/general"
    assert first.group(2) == "Allgemein"


# --- A change without commit ------------------------------------------------------------------


@pytest.fixture
def info_without_commit(monkeypatch: pytest.MonkeyPatch) -> BuildInfo:
    """Shows a release whose only change has no public commit, as in the GitHub image.

    :param monkeypatch: Pytest's monkeypatch fixture.
    :return: The fake build information in use.
    """
    info = BuildInfo(version="2026.11.3", changes=(Change("Add export", ""),))
    monkeypatch.setitem(templates.env.globals, "build_info", lambda: info)
    monkeypatch.setattr("tutti.admin.app_routes.build_info", lambda: info)
    return info


def test_changelog_modal_shows_change_without_commit_link(
    client: TestClient, settings: Settings, db_session: Session, info_without_commit: BuildInfo
) -> None:
    """A change with an empty commit is listed in the modal, but without a commit link."""
    logged_in_member(client, settings, db_session)

    page = client.get("/g/beispiel").text
    modal = page[page.index('id="nw-changelog"') :]

    assert "Add export" in modal
    assert "/commit/" not in modal


def test_admin_general_shows_change_without_commit_link(
    client: TestClient, settings: Settings, db_session: Session, info_without_commit: BuildInfo
) -> None:
    """A change with an empty commit is listed on /admin/general without a commit link."""
    logged_in_member(client, settings, db_session, admin=True)

    page = client.get("/admin/general").text

    assert "Add export" in page
    assert "/commit/" not in page


# --- scripts/build_info.sh --------------------------------------------------------------------


def run_script(
    tmp_path: Path, changes: str, *args: str
) -> tuple[subprocess.CompletedProcess[str], Path]:
    """Runs ``build_info.sh`` with a changes file and a target inside ``tmp_path``.

    :param tmp_path: Directory for the changes file and the output.
    :param changes: Content of the changes file.
    :param args: Arguments before the changes file: version, revision, previous tag.
    :return: The finished process and the path of the written JSON file.
    """
    changes_file = tmp_path / "changes.txt"
    changes_file.write_text(changes, encoding="utf-8")
    target = tmp_path / "build_info.json"
    result = subprocess.run(
        ["sh", str(SCRIPT), *args, str(changes_file)],
        capture_output=True,
        text=True,
        env={**os.environ, "BUILD_INFO_FILE": str(target)},
        check=False,
    )
    return result, target


@requires_jq
def test_script_writes_version_fields_and_change_with_hash(tmp_path: Path) -> None:
    """A normal line yields all fields, the hash and the subject, and created is ISO 8601 Z."""
    result, target = run_script(
        tmp_path, f"abc1234{SEP}Add setlist export\n", "2026.11.3", "f" * 40, "2026.11.2"
    )

    assert result.returncode == 0
    data = json.loads(target.read_text(encoding="utf-8"))
    assert data["version"] == "2026.11.3"
    assert data["revision"] == "f" * 40
    assert data["previous_tag"] == "2026.11.2"
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z", data["created"])
    assert data["changes"] == [{"commit": "abc1234", "subject": "Add setlist export"}]
    assert json.loads(result.stdout) == data


@requires_jq
def test_script_accepts_empty_hash_of_github_format(tmp_path: Path) -> None:
    """A line with empty hash keeps an empty commit and the full subject."""
    result, target = run_script(tmp_path, f"{SEP}Add export\n", "2026.11.3", "abc", "")

    assert result.returncode == 0
    data = json.loads(target.read_text(encoding="utf-8"))
    assert data["previous_tag"] == ""
    assert data["changes"] == [{"commit": "", "subject": "Add export"}]


@requires_jq
def test_script_keeps_separator_inside_subject(tmp_path: Path) -> None:
    """A separator inside the subject stays part of the subject."""
    result, target = run_script(tmp_path, f"abc1234{SEP}Fix a{SEP}b\n", "2026.11.3", "abc", "x")

    assert result.returncode == 0
    data = json.loads(target.read_text(encoding="utf-8"))
    assert data["changes"] == [{"commit": "abc1234", "subject": f"Fix a{SEP}b"}]


@requires_jq
def test_script_empty_changes_file_gives_no_changes(tmp_path: Path) -> None:
    """An empty changes file gives an empty list of changes."""
    result, target = run_script(tmp_path, "", "2026.11.3", "abc", "2026.11.2")

    assert result.returncode == 0
    assert json.loads(target.read_text(encoding="utf-8"))["changes"] == []


@requires_jq
def test_script_with_too_few_arguments_exits_with_2(tmp_path: Path) -> None:
    """Fewer than four arguments print the usage and exit with status 2."""
    target = tmp_path / "build_info.json"
    result = subprocess.run(
        ["sh", str(SCRIPT), "2026.11.3", "abc", "x"],
        capture_output=True,
        text=True,
        env={**os.environ, "BUILD_INFO_FILE": str(target)},
        check=False,
    )

    assert result.returncode == 2
    assert "Usage" in result.stderr
    assert not target.exists()
