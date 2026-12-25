# SPDX-License-Identifier: AGPL-3.0-or-later
"""Turns skipped tests into failures where every tool must be there, i.e. in CI (#1106).

A test that needs Chromium, git, jq or Tesseract skips itself where the program is missing. That is
right on a developer's machine, but in CI it hid 96 tests nobody ran anywhere. With
``FAIL_ON_SKIP=1`` a skipped test, or a skipped test file, counts as failed unless ``ALLOWED`` names
it. ``tests/conftest.py`` imports the two hooks, ``tests/test_skip_guard.py`` checks them.
"""

import os
from collections.abc import Generator

import pytest

#: Environment variable that switches the check on
VARIABLE = "FAIL_ON_SKIP"

#: Tests that may skip themselves in CI, by node id without parameters, with the reason
ALLOWED = {
    "tests/test_inventar_attachments.py::test_heif_photo_is_accepted_and_stored_as_jpeg": (
        "the pi_heif wheels only decode, so the test cannot create its HEIF photo"
    ),
}


def refuse_skip[Report: (pytest.TestReport, pytest.CollectReport)](report: Report) -> Report:
    """Makes a skipped report a failed one when the check is on.

    An expected failure (``xfail``) is reported as skipped too and stays as it is.

    :param report: Report of a test phase or of collecting a file.
    :return: The same report, changed if the skip is not allowed.
    """
    if not os.environ.get(VARIABLE) or not report.skipped or hasattr(report, "wasxfail"):
        return report
    # Parameters follow in brackets, the xdist group after an "@"
    test = report.nodeid.split("[")[0].split("@")[0]
    if test in ALLOWED:
        return report
    reason = report.longrepr[2] if isinstance(report.longrepr, tuple) else report.longrepr
    report.outcome = "failed"
    report.longrepr = (
        f"{report.nodeid} was skipped, which {VARIABLE} forbids: {reason}\n"
        "Install what is missing in the CI job, or name the test in ALLOWED (tests/skip_guard.py)."
    )
    return report


# tryfirst makes the wrappers the outermost ones, so they see the report as pytest left it
@pytest.hookimpl(wrapper=True, tryfirst=True)
def pytest_runtest_makereport() -> Generator[None, pytest.TestReport, pytest.TestReport]:
    """Checks the report of every phase of a test.

    :return: Generator around the other hooks, returns the report.
    """
    return refuse_skip((yield))


@pytest.hookimpl(wrapper=True, tryfirst=True)
def pytest_make_collect_report() -> Generator[None, pytest.CollectReport, pytest.CollectReport]:
    """Checks the report of collecting a file, which can skip itself as a whole.

    :return: Generator around the other hooks, returns the report.
    """
    return refuse_skip((yield))
