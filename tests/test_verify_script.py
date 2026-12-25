# SPDX-License-Identifier: AGPL-3.0-or-later
"""Checks the test selection and the argument handling of scripts/verify.sh (#774).

The script is run against a throwaway git repository with empty stand-ins for the test files.
``--quick --list`` only prints the selection; the real runs use stub ``uv``, ``make`` and ``docker``
commands that record their arguments, so nothing but the script logic is executed.
"""

import os
import shutil
import subprocess
from pathlib import Path

import pytest

# The script only runs in checkouts, where git exists; the CI job installs it for these tests
pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="git is not installed")

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "verify.sh"

STAND_INS = (
    "tests/test_ausschuss_module.py",
    "tests/test_access.py",
    "tests/test_tenant_isolation.py",
    "tests/test_api_isolation.py",
    "tests/test_app.py",
    "tests/test_docs_english.py",
    "tests/test_public_tree.py",
    "tests/test_migration_0066.py",
    "tests/test_migration_0068.py",
    "tests/test_import_review.py",
    "tests/test_import_vision.py",
    "tests/test_score_files.py",
    "tests/test_setlists.py",
    "tests/test_templating.py",
    "tests/test_i18n.py",
    "tests/test_compose_env.py",
    "tests/test_verify_script.py",
    "tests/conftest.py",
    "src/tutti/modules/ausschuss/routes.py",
    "src/tutti/modules/importer/vision.py",
    "src/tutti/modules/noten/service.py",
    "src/tutti/modules/unknown/pages.py",
    "src/tutti/access.py",
    "src/tutti/odd_name.py",
    "src/tutti/templates/base.html",
    "src/tutti/locale/en/messages.po",
    "src/tutti/models/score.py",
    "alembic/versions/0066_example.py",
    "docs/entwicklung.md",
    "compose.yaml",
    "scripts/verify.sh",
)


def git(repo: Path, *arguments: str) -> None:
    """Runs a git command in the given repository and fails the test if it fails."""
    subprocess.run(["git", "-C", str(repo), *arguments], check=True, capture_output=True)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """Creates a repository with the stand-in files, committed, with origin/develop at HEAD."""
    git(tmp_path, "init", "-q")
    git(tmp_path, "config", "user.email", "test@example.test")
    git(tmp_path, "config", "user.name", "Test")
    for name in STAND_INS:
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text("")
    (tmp_path / "tests/test_app.py").write_text("def test_models_match_the_migrations(): pass\n")
    git(tmp_path, "add", "-A")
    git(tmp_path, "commit", "-q", "-m", "Initial")
    git(tmp_path, "update-ref", "refs/remotes/origin/develop", "HEAD")
    return tmp_path


def run_script(
    repo: Path, *arguments: str, env: dict[str, str] | None = None
) -> subprocess.CompletedProcess[str]:
    """Runs verify.sh in the repository and returns the finished process without raising."""
    environment = {**os.environ, **(env or {})}
    return subprocess.run(
        ["sh", str(SCRIPT), *arguments],
        cwd=repo,
        capture_output=True,
        text=True,
        env=environment,
    )


def selection(repo: Path, env: dict[str, str] | None = None) -> str:
    """Returns the stdout of ``--quick --list``."""
    result = run_script(repo, "--quick", "--list", env=env)
    assert result.returncode == 0, result.stderr
    return result.stdout


def selected_tests(repo: Path) -> set[str]:
    """Returns the selected test paths (the indented lines of the listing)."""
    return {line.strip() for line in selection(repo).splitlines() if line.startswith("  ")}


@pytest.fixture
def stubs(tmp_path_factory: pytest.TempPathFactory) -> tuple[Path, Path]:
    """Creates stub uv, make and docker commands; returns (bin directory, call log).

    Every call appends its name and one argument per line, then a ``--`` separator to the log.
    """
    bin_dir = tmp_path_factory.mktemp("bin")
    log = bin_dir / "calls.log"
    for name in ("uv", "make", "docker"):
        stub = bin_dir / name
        stub.write_text(
            f'#!/bin/sh\n{{ echo "{name}"; printf "%s\\n" "$@"; echo "--"; }} >> "{log}"\n'
        )
        stub.chmod(0o755)
    return bin_dir, log


def stub_env(bin_dir: Path, **extra: str) -> dict[str, str]:
    """Environment with the stub directory first in PATH and no TEST_DATABASE_URL by default."""
    environment = {"PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}", "TEST_DATABASE_URL": ""}
    environment.update(extra)
    return environment


def test_script_carries_the_stop_hook_marker() -> None:
    """The stop hook only runs the quick mode if the marker line is there."""
    assert "# stop-verify: quick" in SCRIPT.read_text()


def test_without_changes_only_lint_is_announced(repo: Path) -> None:
    """No change means no tests and a lint-only run."""
    assert "Tests: none selected, lint only" in selection(repo)


def test_module_change_selects_the_module_tests(repo: Path) -> None:
    """A file of the ausschuss module selects its tests but not the isolation sweep."""
    (repo / "src/tutti/modules/ausschuss/routes.py").write_text("# changed\n")
    assert selected_tests(repo) == {"tests/test_ausschuss_module.py"}


def test_importer_change_selects_the_import_tests(repo: Path) -> None:
    """The importer module maps to the test_import_* files, not to test_vision* by name."""
    (repo / "src/tutti/modules/importer/vision.py").write_text("# changed\n")
    assert selected_tests(repo) == {
        "tests/test_import_review.py",
        "tests/test_import_vision.py",
    }


def test_noten_change_selects_score_and_setlist_tests(repo: Path) -> None:
    """The noten module maps to score and setlist tests even for a generic file name."""
    (repo / "src/tutti/modules/noten/service.py").write_text("# changed\n")
    assert selected_tests(repo) == {"tests/test_score_files.py", "tests/test_setlists.py"}


def test_access_change_adds_migration_and_isolation_tests(repo: Path) -> None:
    """Changing access.py selects its own tests, the models/migrations check and the sweeps."""
    (repo / "src/tutti/access.py").write_text("# changed\n")
    assert selected_tests(repo) == {
        "tests/test_access.py",
        "tests/test_app.py",
        "tests/test_tenant_isolation.py",
        "tests/test_api_isolation.py",
    }


def test_migration_change_selects_the_migration_tests(repo: Path) -> None:
    """A migration selects all test_migration_* files plus the consistency and isolation tests."""
    (repo / "alembic/versions/0066_example.py").write_text("# changed\n")
    assert selected_tests(repo) >= {
        "tests/test_migration_0066.py",
        "tests/test_migration_0068.py",
        "tests/test_app.py",
        "tests/test_tenant_isolation.py",
    }


def test_deleted_migration_still_selects_the_migration_tests(repo: Path) -> None:
    """A deleted source file still counts; only the tests are filtered by existence."""
    (repo / "alembic/versions/0066_example.py").unlink()
    assert "tests/test_migration_0066.py" in selected_tests(repo)


def test_docs_change_selects_the_docs_tests(repo: Path) -> None:
    """A docs page selects the English-version and public-tree tests."""
    (repo / "docs/entwicklung.md").write_text("changed\n")
    assert selected_tests(repo) == {"tests/test_docs_english.py", "tests/test_public_tree.py"}


def test_template_locale_compose_and_script_mappings(repo: Path) -> None:
    """Templates, locale files, compose files and verify.sh map to their dedicated tests."""
    (repo / "src/tutti/templates/base.html").write_text("changed\n")
    assert selected_tests(repo) == {"tests/test_templating.py"}
    git(repo, "checkout", "-q", "--", ".")
    (repo / "src/tutti/locale/en/messages.po").write_text("changed\n")
    assert selected_tests(repo) == {"tests/test_i18n.py"}
    git(repo, "checkout", "-q", "--", ".")
    (repo / "compose.yaml").write_text("changed\n")
    assert selected_tests(repo) == {"tests/test_compose_env.py"}
    git(repo, "checkout", "-q", "--", ".")
    (repo / "scripts/verify.sh").write_text("changed\n")
    assert selected_tests(repo) == {"tests/test_verify_script.py"}


def test_committed_changes_against_develop_count_too(repo: Path) -> None:
    """Changes already committed on the branch are part of the selection."""
    (repo / "tests/test_app.py").write_text("# changed\n")
    git(repo, "commit", "-q", "-am", "Change")
    assert "tests/test_app.py" in selected_tests(repo)


@pytest.mark.parametrize(
    "path", ["tests/conftest.py", "pyproject.toml", "src/tutti/models/score.py"]
)
def test_broad_change_selects_the_smoke_set_not_the_whole_suite(repo: Path, path: str) -> None:
    """Helpers and models add the smoke set; the listing names the cause and lists the tests."""
    (repo / path).write_text("# changed\n")
    output = selection(repo)
    assert f"broad change: {path}, smoke set added" in output
    assert "Tests: all" not in output
    assert "tests/test_app.py" in selected_tests(repo)


def test_model_file_selects_the_tests_of_its_module(repo: Path) -> None:
    """A changed model also selects the tests of the module it belongs to, next to the smoke set."""
    (repo / "src/tutti/models").mkdir(exist_ok=True)
    (repo / "src/tutti/models/committee.py").write_text("# changed\n")
    assert selected_tests(repo) == {"tests/test_app.py", "tests/test_ausschuss_module.py"}


def test_deleted_model_file_still_selects_module_and_smoke_tests(repo: Path) -> None:
    """A removed model file counts as changed: its module tests and the smoke test are selected."""
    (repo / "src/tutti/models").mkdir(exist_ok=True)
    (repo / "src/tutti/models/committee.py").write_text("# model\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "Add model")
    git(repo, "update-ref", "refs/remotes/origin/develop", "HEAD")
    (repo / "src/tutti/models/committee.py").unlink()
    assert selected_tests(repo) == {"tests/test_app.py", "tests/test_ausschuss_module.py"}


def test_broad_change_without_smoke_test_warns(repo: Path) -> None:
    """Without a models-match-migrations test, stderr warns after a broad change."""
    (repo / "tests/test_app.py").write_text("")
    (repo / "tests/conftest.py").write_text("# changed\n")
    result = run_script(repo, "--quick", "--list")
    assert result.returncode == 0
    assert "no smoke test found" in result.stderr


def test_core_file_without_tests_warns_about_the_full_suite(repo: Path) -> None:
    """A file under src/tutti/ without matching tests gets a note on stderr."""
    (repo / "src/tutti/odd_name.py").write_text("# changed\n")
    result = run_script(repo, "--quick", "--list")
    assert "Tests: none selected" in result.stdout
    assert "no matching tests for src/tutti/odd_name.py" in result.stderr
    assert "run the full suite before the PR" in result.stderr


def test_missing_origin_develop_is_reported(repo: Path) -> None:
    """Without origin/develop only the work tree counts, and stderr says so."""
    git(repo, "update-ref", "-d", "refs/remotes/origin/develop")
    (repo / "docs/entwicklung.md").write_text("changed\n")
    result = run_script(repo, "--quick", "--list")
    assert result.returncode == 0
    assert "origin/develop is missing" in result.stderr
    assert "tests/test_docs_english.py" in result.stdout


def test_worker_count_comes_from_the_environment_or_the_container_limit(repo: Path) -> None:
    """VERIFY_WORKERS wins; with TEST_DATABASE_URL set the default is at most 2."""
    (repo / "docs/entwicklung.md").write_text("changed\n")
    assert "Workers: 5" in selection(repo, env={"VERIFY_WORKERS": "5"})
    capped = selection(repo, env={"VERIFY_WORKERS": "", "TEST_DATABASE_URL": "postgresql://x"})
    workers = int(capped.split("Workers: ")[1].split()[0])
    assert 1 <= workers <= 2


def test_invalid_worker_count_is_a_usage_error(repo: Path) -> None:
    """A non-numeric VERIFY_WORKERS stops the script with exit code 2."""
    result = run_script(repo, "--quick", "--list", env={"VERIFY_WORKERS": "many"})
    assert result.returncode == 2
    assert "VERIFY_WORKERS" in result.stderr


def test_unknown_argument_is_a_usage_error(repo: Path) -> None:
    """An unknown argument prints the usage and exits with 2."""
    result = run_script(repo, "--bogus")
    assert result.returncode == 2
    assert "usage:" in result.stderr


def test_list_without_quick_is_a_usage_error(repo: Path) -> None:
    """--list only makes sense together with --quick."""
    result = run_script(repo, "--list")
    assert result.returncode == 2
    assert "--list needs --quick" in result.stderr


def test_path_with_spaces_reaches_ruff_and_pytest_intact(
    repo: Path, stubs: tuple[Path, Path]
) -> None:
    """A changed test file with a space in its name is passed as one argument."""
    bin_dir, log = stubs
    (repo / "tests/test_my file.py").write_text("# new\n")
    result = run_script(repo, "--quick", env=stub_env(bin_dir))
    assert result.returncode == 0, result.stderr
    assert "\ntests/test_my file.py\n" in log.read_text()
    assert "Tests (1):" in result.stdout


def test_services_start_without_database_url_when_docker_exists(
    repo: Path, stubs: tuple[Path, Path]
) -> None:
    """With tests selected, no TEST_DATABASE_URL and docker on PATH, make services runs."""
    bin_dir, log = stubs
    (repo / "tests/test_app.py").write_text("# changed\n")
    result = run_script(repo, "--quick", env=stub_env(bin_dir))
    assert result.returncode == 0, result.stderr
    assert "make\nservices\n" in log.read_text()


def test_services_are_skipped_with_database_url(repo: Path, stubs: tuple[Path, Path]) -> None:
    """With TEST_DATABASE_URL set, make services is not called and a note says so."""
    bin_dir, log = stubs
    (repo / "tests/test_app.py").write_text("# changed\n")
    result = run_script(repo, "--quick", env=stub_env(bin_dir, TEST_DATABASE_URL="postgresql://x"))
    assert result.returncode == 0, result.stderr
    assert "make\n" not in log.read_text()
    assert "not starting services" in result.stderr


def test_services_are_skipped_when_nothing_is_selected(
    repo: Path, stubs: tuple[Path, Path]
) -> None:
    """A lint-only quick run does not start the services."""
    bin_dir, log = stubs
    (repo / "docs").mkdir(exist_ok=True)
    (repo / "README.md").write_text("changed\n")
    result = run_script(repo, "--quick", env=stub_env(bin_dir))
    assert result.returncode == 0, result.stderr
    assert not log.exists() or "make\n" not in log.read_text()


def test_broad_change_runs_only_the_smoke_set(repo: Path, stubs: tuple[Path, Path]) -> None:
    """After a broad change pytest gets the smoke test path, never a bare whole-suite call."""
    bin_dir, log = stubs
    (repo / "tests/conftest.py").write_text("# changed\n")
    result = run_script(repo, "--quick", env=stub_env(bin_dir, VERIFY_WORKERS="3"))
    assert result.returncode == 0, result.stderr
    calls = log.read_text()
    assert "uv\nrun\npytest\n-q\ntests/test_app.py\n--\n" in calls
