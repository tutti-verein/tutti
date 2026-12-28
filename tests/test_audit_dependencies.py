# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests of scripts/audit_dependencies.py, the check for known vulnerabilities (#1106).

Only the reading of the result and the notification; pip-audit itself needs the network and runs in
the workflow.
"""

import importlib.util
import json
import subprocess
from collections.abc import Callable
from pathlib import Path
from types import ModuleType

import pytest

SCRIPT = Path(__file__).parent.parent / "scripts" / "audit_dependencies.py"

#: Shape of ``pip-audit --format json``: a clean package, one with a fix, one without
RESULT = {
    "dependencies": [
        {"name": "clean", "version": "1.0", "vulns": []},
        {
            "name": "reader",
            "version": "2.0",
            "vulns": [
                {"id": "PYSEC-1", "aliases": ["CVE-2026-1", "GHSA-a"], "fix_versions": ["2.1"]}
            ],
        },
        {
            "name": "painter",
            "version": "3.0",
            "vulns": [{"id": "GHSA-<b>", "aliases": [], "fix_versions": []}],
        },
    ],
    "fixes": [],
}


@pytest.fixture(scope="module")
def script() -> ModuleType:
    """Loads the script, which is no part of the package.

    :return: The module.
    """
    spec = importlib.util.spec_from_file_location("audit_dependencies", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def pip_audit(output: dict | None) -> Callable[..., subprocess.CompletedProcess[str]]:
    """Builds a stand-in for ``subprocess.run`` in which pip-audit ends with 1.

    :param output: What pip-audit writes as its result, ``None`` for no file.
    :return: The function; the export by uv succeeds.
    """

    def run(command: list[str], **options: object) -> subprocess.CompletedProcess[str]:
        """Stands in for uv and pip-audit."""
        if command[0] == "uv":
            return subprocess.CompletedProcess(command, 0)
        if output is not None:
            Path(command[command.index("--output") + 1]).write_text(json.dumps(output))
        return subprocess.CompletedProcess(command, 1)

    return run


def test_findings_name_package_advisory_and_fix(script: ModuleType) -> None:
    """Each advisory becomes one line with the CVE number and the fixed version, if any."""
    assert [finding.describe() for finding in script.parse(RESULT)] == [
        "reader 2.0: PYSEC-1 (CVE-2026-1), behoben in 2.1",
        "painter 3.0: GHSA-<b>, noch ohne Behebung",
    ]


@pytest.mark.parametrize("ignored", ["GHSA-c", "CVE-2026-2"])
@pytest.mark.parametrize(("fix_versions", "reported"), [([], 0), (["3.1"], 1)])
def test_exception_ends_with_the_first_fixed_version(
    script: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    ignored: str,
    fix_versions: list[str],
    reported: int,
) -> None:
    """An entry in IGNORED, by id or alias, only hides an advisory while there is no fix."""
    advisory = {"id": "GHSA-c", "aliases": ["CVE-2026-2"], "fix_versions": fix_versions}
    package = {"name": "painter", "version": "3.0", "vulns": [advisory]}
    monkeypatch.setattr(script, "IGNORED", {ignored: "not used here"})
    # pip-audit ends with 1 in both cases, it does not know the exceptions
    monkeypatch.setattr(script.subprocess, "run", pip_audit({"dependencies": [package]}))

    assert len(script.audit(tmp_path)) == reported


def test_package_that_could_not_be_checked_is_an_error(script: ModuleType) -> None:
    """A skipped package must not look like a clean one."""
    with pytest.raises(ValueError, match="private not checked"):
        script.parse({"dependencies": [{"name": "private", "skip_reason": "not on PyPI"}]})


def test_message_escapes_what_telegram_would_read_as_a_tag(script: ModuleType) -> None:
    """The notification is HTML, names from outside are escaped."""
    text = script.message("develop & main", script.parse(RESULT))

    assert text.startswith("<b>develop &amp; main</b>: bekannte Lücken")
    assert "GHSA-&lt;b&gt;" in text


def test_failed_check_is_reported(
    script: ModuleType, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A check that breaks off ends with 1 and leaves a line for the notification."""

    def broken(directory: Path) -> None:
        """Fails like pip-audit without a network."""
        raise subprocess.CalledProcessError(1, ["uvx"])

    report = tmp_path / "report.html"
    monkeypatch.setattr(script, "audit", broken)
    monkeypatch.setattr(script.sys, "argv", ["x", "--name", "main", "--report", str(report)])

    assert script.main() == 1
    assert report.read_text() == "<b>main</b>: Prüfung der Abhängigkeiten fehlgeschlagen\n"


@pytest.mark.parametrize("output", [None, {"dependencies": [], "fixes": []}])
def test_failed_check_is_no_clean_result(
    script: ModuleType, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, output: dict | None
) -> None:
    """pip-audit ends with 1 for findings and for failures; without findings it is a failure."""
    monkeypatch.setattr(script.subprocess, "run", pip_audit(output))

    with pytest.raises(subprocess.CalledProcessError):
        script.audit(tmp_path)


def test_cache_is_not_the_one_of_the_user(
    script: ModuleType, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """pip-audit refuses a ``~/.cache`` others may write to, it gets a temporary one (#1343)."""
    commands = []
    stand_in = pip_audit(RESULT)

    def run(command: list[str], **options: object) -> subprocess.CompletedProcess[str]:
        """Notes the call and passes it on."""
        commands.append(command)
        return stand_in(command, **options)

    monkeypatch.setattr(script.subprocess, "run", run)
    script.audit(tmp_path)

    command = commands[-1]
    cache = Path(command[command.index("--cache-dir") + 1])
    assert cache.parent == Path(command[command.index("--output") + 1]).parent
