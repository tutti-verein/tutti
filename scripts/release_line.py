# SPDX-License-Identifier: AGPL-3.0-or-later
"""Checks that a release with a breaking change starts a new release line (#1333).

Every release gets its image tag ``YYYY.MM.N`` and the tag of its line, ``v1`` to begin with. Who
runs Tutti with ``v1`` gets every update that needs no work by hand; the next breaking change
raises ``RELEASE_LINE`` in ``src/tutti/build_info.py`` and ``v1`` stays at the release before it.
Forgetting that would push the breaking change to everybody on ``v1``, so the CI of the private
repository runs this script on every pull request to main:

    SERVER=… REPO=<owner>/<repo> TOKEN=… python scripts/release_line.py ../old <pull request>

``../old`` holds the source of the last release. The script reads the commits of the pull request
from the Forgejo API and looks for the label ``Compat/Breaking`` at the pull requests behind them,
at the release pull request itself and at the issues any of them fixes or refers to (``Refs`` as in
the release notes: a part of a breaking change may already break something). A commit that belongs
to no pull request ends the check, except for merges of one branch into another. A line may never
go down and never skip a number. The first release with a line has nothing to compare with and
always passes.

Runs with a bare Python, the packages of the app are not needed. Exit code 0 when the line fits, 1
with the reason otherwise, also when the API cannot be read: an unread label must not pass.
"""

import json
import os
import re
import sys
import urllib.error
import urllib.request
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

BUILD_INFO = Path("src/tutti/build_info.py")
BREAKING_LABEL = "Compat/Breaking"

# The workflows read the same line with sed, so its form is fixed
LINE_PATTERN = re.compile(r"^RELEASE_LINE = ([1-9]\d*)$", re.MULTILINE)
# Subject of a squash commit, "Add setlist export (#42)", or of a merged module,
# "Merge pull request 'Add accounting' (#42) from module/buchhaltung into develop"
SQUASHED = re.compile(r"\(#(\d+)\)$")
MERGED = re.compile(r"^Merge pull request '.*' \(#(\d+)\) from ")
# "Fixes #1", "Refs: #1, #2 und #3"
NAMED_ISSUES = re.compile(
    r"\b(?:fix(?:es|ed)?|close[sd]?|resolve[sd]?|refs?):?\s+(#\d+(?:(?:\s*,\s*|\s+(?:und|and)\s+)#\d+)*)",
    re.IGNORECASE,
)

# Reads one path of the repository API, e.g. "pulls/42", and returns the parsed answer, None when
# there is no such object
Fetch = Callable[[str], Any]


def read_line(source: Path) -> int | None:
    """Reads the release line of a source tree.

    :param source: Root of the source tree.
    :return: The number of the line, ``None`` for a release from before the lines.
    """
    found = LINE_PATTERN.search((source / BUILD_INFO).read_text(encoding="utf-8"))
    return int(found[1]) if found else None


def release_commits(fetch: Fetch, number: int) -> list[dict[str, Any]]:
    """Reads all commits of a pull request.

    :param fetch: Reads a path of the repository API.
    :param number: Number of the release pull request.
    :return: The commits, newest first.
    """
    commits: list[dict[str, Any]] = []
    page = 1
    # Up to the first empty page, the server limits the size of a page
    while found := fetch(
        f"pulls/{number}/commits?limit=50&page={page}&verification=false&files=false"
    ):
        commits += found
        page += 1
    return commits


def pull_request_of(fetch: Fetch, commit: dict[str, Any]) -> int | None:
    """Finds the pull request a commit came with.

    Its number usually stands in the subject. Somebody who merges by hand may leave it out, then the
    server knows it.

    :param fetch: Reads a path of the repository API.
    :param commit: Commit as the API describes it.
    :return: The number, ``None`` for the merge of one branch into another.
    :raises SystemExit: When a commit with changes of its own belongs to no pull request.
    """
    subject = commit["commit"]["message"].split("\n", 1)[0]
    if match := SQUASHED.search(subject) or MERGED.search(subject):
        return int(match[1])
    if pull := fetch(f"commits/{commit['sha']}/pull"):
        return int(pull["number"])
    if len(commit["parents"]) > 1:
        return None
    raise SystemExit(f"No pull request found for {commit['sha'][:8]} ({subject}), check it by hand")


def is_breaking(fetch: Fetch, number: int) -> bool:
    """Tells whether a pull request or an issue it names carries the label for breaking changes.

    :param fetch: Reads a path of the repository API.
    :param number: Number of the pull request.
    :return: Whether the change is breaking.
    """
    pull = read_item(fetch, f"pulls/{number}")
    if has_breaking_label(pull):
        return True
    issues = named_issues(pull.get("body") or "")
    return any(has_breaking_label(read_item(fetch, f"issues/{issue}")) for issue in issues)


def named_issues(body: str) -> list[int]:
    """Finds the issues a description fixes or refers to.

    :param body: Description of a pull request.
    :return: Their numbers, each once.
    """
    groups = NAMED_ISSUES.findall(body)
    return list(
        dict.fromkeys(int(number) for group in groups for number in re.findall(r"\d+", group))
    )


def read_item(fetch: Fetch, path: str) -> dict[str, Any]:
    """Reads an issue or a pull request that has to be there.

    :param fetch: Reads a path of the repository API.
    :param path: Its path, e.g. ``issues/5``.
    :return: The answer.
    :raises SystemExit: When there is none, its labels would stay unknown.
    """
    if (item := fetch(path)) is None:
        raise SystemExit(f"{path} not found, its labels cannot be checked")
    return dict(item)


def has_breaking_label(item: dict[str, Any]) -> bool:
    """Tells whether an issue or a pull request carries the label for breaking changes.

    :param item: Answer of the API for it.
    :return: Whether the label is set.
    """
    return any(label["name"] == BREAKING_LABEL for label in item.get("labels") or [])


def check(old: int | None, new: int | None, breaking: Callable[[], list[int]]) -> str:
    """Compares the lines of the last and the next release.

    :param old: Line of the last release, ``None`` from before the lines.
    :param new: Line of the next release.
    :param breaking: Finds the breaking pull requests, only called when the answer depends on them.
    :return: What was found, for the log.
    :raises SystemExit: When the line does not fit, with the reason.
    """
    if new is None:
        raise SystemExit(f"{BUILD_INFO} has no line of the form RELEASE_LINE = <number>")
    if old is None:
        return f"First release with a line (v{new}), nothing to compare with"
    if new not in (old, old + 1):
        raise SystemExit(f"The line goes from v{old} to v{new}, allowed are v{old} and v{old + 1}")
    if new == old + 1:
        return f"New line v{new}, v{old} stays at the last release"
    if numbers := breaking():
        listed = ", ".join(f"#{number}" for number in numbers)
        raise SystemExit(
            f"Breaking changes in this release ({listed}), but the line is still v{old}."
            f" Set RELEASE_LINE = {old + 1} in {BUILD_INFO}, or take the label {BREAKING_LABEL}"
            " off if nobody has to do anything for this update, and run the check again"
        )
    return f"No breaking change, the line stays v{old}"


def fetch_from_forgejo(path: str) -> Any:
    """Reads a path of the repository API with the token of the job.

    :param path: Path below the repository.
    :return: The parsed answer, ``None`` when the server knows no such object.
    """
    request = urllib.request.Request(  # noqa: S310  (the address comes from the workflow)
        f"{os.environ['SERVER']}/api/v1/repos/{os.environ['REPO']}/{path}",
        headers={"Authorization": f"token {os.environ['TOKEN']}"},
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:  # noqa: S310
            return json.load(response)
    except urllib.error.HTTPError as error:
        if error.code == 404:
            return None
        raise


def main(old_source: str, number: str, fetch: Fetch = fetch_from_forgejo) -> None:
    """Runs the check for a release pull request.

    :param old_source: Folder with the source of the last release.
    :param number: Number of the release pull request.
    :param fetch: Reads a path of the repository API.
    :raises SystemExit: When the line does not fit.
    """

    def breaking() -> list[int]:
        # A big release has more than a hundred pull requests, one by one took over a minute
        with ThreadPoolExecutor(max_workers=6) as pool:
            commits = release_commits(fetch, int(number))
            found = pool.map(lambda commit: pull_request_of(fetch, commit), commits)
            # The release pull request too: a hotfix has no other one
            pulls = list(dict.fromkeys([*(pull for pull in found if pull), int(number)]))
            hits = pool.map(lambda pull: is_breaking(fetch, pull), pulls)
            return [pull for pull, hit in zip(pulls, hits, strict=True) if hit]

    new_source = Path(__file__).resolve().parents[1]
    print(check(read_line(Path(old_source)), read_line(new_source), breaking))


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("Usage: release_line.py <source of the last release> <pull request>")
    main(sys.argv[1], sys.argv[2])
