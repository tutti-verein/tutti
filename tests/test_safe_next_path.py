# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for ``safe_next_path``, the check of every redirect target taken from a request (#537).

Browsers drop tabs and line breaks from URLs and read a backslash like a slash, so these
characters anywhere in a path could turn a local target into one on another host.
"""

import pytest

from tutti.auth.session import safe_next_path


@pytest.mark.parametrize(
    "target",
    [
        "/\t/evil.example",
        "/\r/evil.example",
        "/\n/evil.example",
        "/\r\n/evil.example",
        "/\x00/evil.example",
        "/\x7f/evil.example",
        "/\\evil.example",
        "/g/\\\\evil.example",
        "//evil.example",
        "///evil.example",
        "https://evil.example/",
        "javascript:alert(1)",
        "evil.example",
        "",
    ],
)
def test_foreign_or_unsafe_targets_fall_back_to_the_start_page(target: str) -> None:
    """Targets that are not plainly local, or carry characters a browser rewrites, become ``/``.

    :param target: Redirect target as it came in.
    """
    assert safe_next_path(target) == "/"


@pytest.mark.parametrize(
    "target",
    [
        "/",
        "/g/beispiel",
        "/g/beispiel/scores?tab=1&q=M%C3%A4rsche",
        "/g/beispiel/profile#instrumente",
        "/%09/evil.example",
        "/g/beispiel/scores?next=//evil.example",
        "/.//x",
        "/@evil.example",
        "/g/märsche",
    ],
)
def test_local_paths_stay_as_they_are(target: str) -> None:
    """Local paths with query and fragment, and already encoded characters, are kept.

    ``/%09/evil.example`` stays: the browser does not decode ``%09`` before resolving, so it
    remains a path on this host.

    :param target: Redirect target as it came in.
    """
    assert safe_next_path(target) == target
