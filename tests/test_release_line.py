# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests of the release line, the image tag ``v1`` next to ``YYYY.MM.N`` (#1333).

``scripts/release_line.py`` runs against made-up answers of the API. The step of the public release
workflow that sets the tags runs for real in a small repository, with a ``docker`` that only
writes down its arguments.
"""

import importlib.util
import os
import subprocess
from collections.abc import Callable
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "release_line.py"
PUBLIC_WORKFLOW = ROOT / ".github" / "workflows" / "release.yaml"
IMAGE = "ghcr.io/example/tutti"


@pytest.fixture(scope="module")
def script() -> ModuleType:
    """Loads the script, which is no part of the package.

    :return: The module.
    """
    spec = importlib.util.spec_from_file_location("release_line", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class Api:
    """Stands in for the Forgejo API with a few pull requests and issues."""

    def __init__(self, subjects: list[str], items: dict[str, dict[str, Any]]) -> None:
        """Keeps the answers.

        :param subjects: First lines of the commits of the release, given out one per page. The
            commit has the first line as its hash and two parents if it starts with "Merge".
        :param items: Answers by path, e.g. ``pulls/2``. The release pull request is ``pulls/10``.
        """
        self.subjects = subjects
        self.items = {"pulls/10": item(), **items}
        self.asked: list[str] = []

    def __call__(self, path: str) -> Any:
        """Answers a request.

        :param path: Path below the repository.
        :return: The answer, ``None`` for an unknown path.
        """
        self.asked.append(path)
        if "/commits?" in path:
            page = int(path.split("page=")[1].split("&")[0])
            return [
                {
                    "sha": subject,
                    "commit": {"message": f"{subject}\n\nRefs #99"},
                    "parents": [{}, {}] if subject.startswith("Merge") else [{}],
                }
                for subject in self.subjects[page - 1 : page]
            ]
        return self.items.get(path)


def item(*labels: str, body: str | None = "") -> dict[str, Any]:
    """Builds the answer for a pull request or an issue.

    :param labels: Names of its labels.
    :param body: Its description.
    :return: The answer.
    """
    return {"labels": [{"name": label} for label in labels], "body": body}


def source(folder: Path, line: int | None) -> Path:
    """Writes a source tree that holds nothing but the line.

    :param folder: Root to create.
    :param line: The line, ``None`` for a release from before the lines.
    :return: The root.
    """
    file = folder / "src" / "tutti" / "build_info.py"
    file.parent.mkdir(parents=True, exist_ok=True)
    text = 'RELEASE_STAGE = "Beta"\n'
    file.write_text(text if line is None else f"{text}RELEASE_LINE = {line}\n", encoding="utf-8")
    return folder


def test_the_source_has_a_line(script: ModuleType) -> None:
    """The constant has the form the script and the workflows read."""
    from tutti.build_info import RELEASE_LINE

    assert script.read_line(ROOT) == RELEASE_LINE


@pytest.fixture
def check(
    script: ModuleType, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> Callable[[Api], None]:
    """Runs the check for pull request 10 with both releases on v1.

    :return: Function that takes the API.
    """
    monkeypatch.setattr(script, "read_line", lambda _source: 1)
    return lambda api: script.main(str(tmp_path), "10", api)


@pytest.mark.parametrize(
    ("subject", "items"),
    [
        ("Rename a setting (#2)", {"pulls/2": item("Compat/Breaking")}),
        (
            "Rename a setting (#2)",
            {"pulls/2": item("Kind/Bug", body="Fixes #5"), "issues/5": item("Compat/Breaking")},
        ),
        (
            "Rename a setting (#2)",
            {
                "pulls/2": item(body="Text.\n\nRefs: #4, #6 und #5"),
                "issues/4": item(),
                "issues/6": item(),
                "issues/5": item("Compat/Breaking"),
            },
        ),
        (
            "Merge pull request 'Add accounting (part 1)' (#2) from module/accounting into develop",
            {"pulls/2": item("Compat/Breaking")},
        ),
        (
            "Add the accounting module",
            {
                "commits/Add the accounting module/pull": {"number": 2},
                "pulls/2": item("Compat/Breaking"),
            },
        ),
    ],
    ids=["pull request", "fixed issue", "one of several issues", "module merge", "no number"],
)
def test_a_breaking_change_on_the_old_line_is_refused(
    check: Callable[[Api], None], subject: str, items: dict[str, dict[str, Any]]
) -> None:
    """The label counts wherever it stands, also on a later page of commits."""
    api = Api(["Fix a typo (#1)", subject], {"pulls/1": item(body=None), **items})
    with pytest.raises(SystemExit, match=r"\(#2\).*still v1.*RELEASE_LINE = 2"):
        check(api)


def test_a_breaking_release_pull_request_is_refused(check: Callable[[Api], None]) -> None:
    """A hotfix goes to main in the release pull request itself."""
    subject = "Rename a setting"
    pull = {"number": 10, **item("Compat/Breaking")}
    api = Api([subject], {f"commits/{subject}/pull": pull, "pulls/10": pull})
    with pytest.raises(SystemExit, match=r"\(#10\)"):
        check(api)


def test_without_a_breaking_change_the_line_stays(
    check: Callable[[Api], None], capsys: pytest.CaptureFixture[str]
) -> None:
    """An issue only mentioned in the text does not count, nor does a merge between branches."""
    subjects = ["Merge branch 'develop' into module/accounting", "Add a list (#2)"]
    api = Api(subjects, {"pulls/2": item("Kind/Feature", body="Similar to #5")})
    check(api)
    assert "the line stays v1" in capsys.readouterr().out
    assert "issues/5" not in api.asked


@pytest.mark.parametrize(
    ("subjects", "items"),
    [
        (["Add a list (#2)"], {}),
        (["Add a list (#2)"], {"pulls/2": item(body="Fixes #5")}),
        (["Add a list"], {}),
    ],
    ids=["unknown pull request", "unknown issue", "commit without pull request"],
)
def test_what_cannot_be_checked_does_not_pass(
    check: Callable[[Api], None], subjects: list[str], items: dict[str, dict[str, Any]]
) -> None:
    """A label nobody could read ends the check with an error."""
    with pytest.raises(SystemExit, match=r"not found|No pull request found"):
        check(Api(subjects, items))


@pytest.mark.parametrize(("old", "new"), [(None, 1), (1, 2)], ids=["first line", "new line"])
def test_a_first_or_raised_line_passes_without_labels(
    script: ModuleType, tmp_path: Path, old: int | None, new: int
) -> None:
    """Breaking changes are fine then, so nothing is looked up."""

    def never() -> list[int]:
        raise AssertionError("labels were read")

    read = script.read_line(source(tmp_path, old))
    assert read == old
    assert f"v{new}" in script.check(read, new, never)


@pytest.mark.parametrize(("old", "new"), [(2, 1), (1, 3), (1, None), (None, None)])
def test_a_wrong_line_is_refused(script: ModuleType, old: int | None, new: int | None) -> None:
    """The line never goes down, skips no number and is never missing."""
    with pytest.raises(SystemExit):
        script.check(old, new, list)


def set_tags(tmp_path: Path, version: str) -> list[str]:
    """Runs the step of the public workflow that sets the image tags.

    The repository has one release from before the lines, two on v1 and two on v2.

    :param tmp_path: Working directory.
    :param version: Release tag the workflow runs for.
    :return: The tags given to ``docker``.
    """
    repo = tmp_path / "repo"
    repo.mkdir()
    env = {
        "PATH": f"{tmp_path / 'bin'}:{os.environ['PATH']}",
        "HOME": str(tmp_path),
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_AUTHOR_NAME": "Test",
        "GIT_AUTHOR_EMAIL": "test@example.org",
        "GIT_COMMITTER_NAME": "Test",
        "GIT_COMMITTER_EMAIL": "test@example.org",
        "GITHUB_REPOSITORY": "Example/Tutti",
        "VERSION": version,
    }

    def git(*arguments: str) -> None:
        subprocess.run(["git", *arguments], cwd=repo, env=env, check=True, capture_output=True)

    git("init", "-q")
    releases = [
        ("2026.12.9", None),
        ("2026.12.10", 1),
        ("2027.01.1", 1),
        ("2027.01.2", 2),
        ("2027.02.1", 2),
    ]
    for tag, line in releases:
        source(repo, line)
        git("add", ".")
        git("commit", "-q", "--allow-empty", "-m", tag)
        git("tag", tag)
    git("checkout", "-q", version)
    (repo / "digests").mkdir()
    (repo / "digests" / "abc").touch()

    docker = tmp_path / "bin" / "docker"
    docker.parent.mkdir()
    docker.write_text(f'#!/bin/sh\necho "$@" >> "{tmp_path}/docker.log"\n', encoding="utf-8")
    docker.chmod(0o755)

    steps = yaml.safe_load(PUBLIC_WORKFLOW.read_text(encoding="utf-8"))["jobs"]["manifest"]["steps"]
    command = next(step["run"] for step in steps if step["name"] == "Create the manifest")
    subprocess.run(["bash", "-e", "-c", command], cwd=repo, env=env, check=True)
    create = (tmp_path / "docker.log").read_text(encoding="utf-8").splitlines()[0].split()
    return [create[i + 1] for i, word in enumerate(create) if word == "--tag"]


@pytest.mark.parametrize(
    ("version", "expected"),
    [
        ("2027.02.1", ["2027.02.1", "latest", "v2"]),
        ("2027.01.2", ["2027.01.2"]),
        ("2027.01.1", ["2027.01.1", "v1"]),
        ("2026.12.10", ["2026.12.10"]),
    ],
    ids=["newest", "older on the new line", "last of the old line", "older on the old line"],
)
def test_the_line_tag_belongs_to_the_newest_release_of_the_line(
    tmp_path: Path, version: str, expected: list[str]
) -> None:
    """A release caught up by hand takes neither ``latest`` nor the line from a newer one."""
    assert set_tags(tmp_path, version) == [f"{IMAGE}:{tag}" for tag in expected]
