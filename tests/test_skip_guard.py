# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests of the check that lets no test skip itself unnoticed in CI (``skip_guard``, #1106)."""

import re
from pathlib import Path

import pytest

from tests.skip_guard import ALLOWED, VARIABLE, refuse_skip

# Runs small test files in a pytest of their own
pytest_plugins = ["pytester"]

ROOT = Path(__file__).parent.parent

TESTS = """
import pytest

def test_runs():
    pass

@pytest.mark.skipif(True, reason="no browser")
def test_marked():
    pass

@pytest.fixture
def browser():
    pytest.skip("no browser")

@pytest.mark.parametrize("width", [390, 1280])
def test_by_fixture(browser, width):
    pass

def test_in_the_body():
    pytest.skip("no encoder")

@pytest.mark.xfail(reason="known")
def test_expected_failure():
    assert False
"""


@pytest.fixture
def run(pytester: pytest.Pytester, monkeypatch: pytest.MonkeyPatch):  # noqa: ANN201
    """Provides ``run(source, on, *arguments)``: a pytest run of one test file with the guard.

    :param pytester: Folder and runner of the inner pytest.
    :param monkeypatch: Sets the variable for it.
    :return: The function, it returns the counts of the summary line.
    """

    def start(source: str, on: bool, *arguments: str) -> dict[str, int]:
        monkeypatch.setenv(VARIABLE, "1" if on else "")
        # The inner run is no worker of the outer one
        monkeypatch.delenv("PYTEST_XDIST_WORKER", raising=False)
        monkeypatch.setenv("PYTHONPATH", str(ROOT))
        pytester.makepyfile(source)
        result = pytester.runpytest_subprocess("-p", "tests.skip_guard", *arguments)
        return result.parseoutcomes()

    return start


def test_skips_stay_skips_without_the_variable(run) -> None:  # noqa: ANN001
    """Locally a missing program is no failure."""
    assert run(TESTS, False) == {"passed": 1, "skipped": 4, "xfailed": 1}


@pytest.mark.parametrize("arguments", [(), ("-n", "1")], ids=["alone", "xdist"])
def test_skips_fail_with_the_variable(run, arguments: tuple[str, ...]) -> None:  # noqa: ANN001
    """Every way to skip is a failure, before the test (an error) or inside it; xfail is none."""
    outcome = run(TESTS, True, *arguments)

    assert outcome == {"passed": 1, "failed": 1, "errors": 3, "xfailed": 1}


def test_skipped_file_fails_with_the_variable(run) -> None:  # noqa: ANN001
    """A file that skips itself while it is read would take all its tests along."""
    source = "import pytest\npytest.skip('no git', allow_module_level=True)\n"

    assert run(source, False) == {"skipped": 1}
    assert run(source, True) == {"errors": 1}


@pytest.mark.parametrize("test", ALLOWED)
def test_allowed_tests_exist(test: str) -> None:
    """A renamed or deleted test leaves no entry behind."""
    path, _, name = test.partition("::")

    assert re.search(rf"^def {name}\(", (ROOT / path).read_text(encoding="utf-8"), re.MULTILINE)


def test_allowed_test_may_skip(monkeypatch: pytest.MonkeyPatch) -> None:
    """An entry of the list is left alone, also with parameters and an xdist group."""
    monkeypatch.setenv(VARIABLE, "1")
    name = next(iter(ALLOWED))
    for nodeid in (name, f"{name}[a]", f"{name}@group"):
        report = pytest.TestReport(nodeid, ("", 0, ""), {}, "skipped", ("f", 1, "x"), "call")
        assert refuse_skip(report).skipped
