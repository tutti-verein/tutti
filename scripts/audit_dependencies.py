# SPDX-License-Identifier: AGPL-3.0-or-later
"""Checks the packages in uv.lock for known vulnerabilities (#1106).

Exports the lock file with its hashes and hands it to pip-audit, which asks the advisory database of
PyPI. Nothing is installed or built from the lock file. A finding is fixed with
``uv lock --upgrade-package <name>``. CI runs this daily and after changes of uv.lock, never for
a pull request: a new advisory would turn unrelated pull requests red.

    uv run python scripts/audit_dependencies.py [--directory <checkout>] [--name <text>]
                                                [--report <file.html>]

Exit code 0 without findings, 1 with findings or when the check itself failed.
"""

import argparse
import html
import json
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

# Runs through uvx in an environment of its own, so it is no dependency of the project. Raise the
# version now and then, the advisories themselves are always the current ones
PIP_AUDIT = "pip-audit@2.10.1"

# Advisories without a fixed version that do not matter here, by id or alias with the reason.
# Without an entry an advisory is reported every day. An entry only counts while there is no fixed
# version: afterwards the advisory is reported again, until the package is upgraded
IGNORED: dict[str, str] = {
    "CVE-2026-137940": "only the division in PIL.ImageMath, which nothing here uses",
}


@dataclass(frozen=True)
class Finding:
    """A known vulnerability of a locked package.

    :param package: Name of the package.
    :param version: Locked version.
    :param advisory: Id of the advisory, with a CVE number where there is one.
    :param fixed_in: Versions with the fix, empty when there is none yet.
    """

    package: str
    version: str
    advisory: str
    fixed_in: tuple[str, ...]

    def describe(self) -> str:
        """Describes the finding in one line for people.

        :return: Package, version, advisory and the fixed versions, in German.
        """
        fix = f"behoben in {', '.join(self.fixed_in)}" if self.fixed_in else "noch ohne Behebung"
        return f"{self.package} {self.version}: {self.advisory}, {fix}"


def parse(result: dict[str, Any]) -> list[Finding]:
    """Reads the findings from the JSON of pip-audit, without those that ``IGNORED`` excuses.

    pip-audit's own ``--ignore-vuln`` would hide an advisory for good, also once a fix is out.

    :param result: Parsed output of ``pip-audit --format json``.
    :return: The findings in the order of pip-audit.
    :raises ValueError: When pip-audit could not check a package, which must not pass as clean.
    """
    findings = []
    for package in result["dependencies"]:
        if "skip_reason" in package:
            raise ValueError(f"{package['name']} not checked: {package['skip_reason']}")
        for advisory in package["vulns"]:
            cve = next((name for name in advisory["aliases"] if name.startswith("CVE-")), "")
            label = f"{advisory['id']} ({cve})" if cve else advisory["id"]
            fixed_in = tuple(advisory["fix_versions"])
            if not fixed_in and not IGNORED.keys().isdisjoint(
                {advisory["id"], *advisory["aliases"]}
            ):
                continue
            findings.append(Finding(package["name"], package["version"], label, fixed_in))
    return findings


def message(name: str, findings: list[Finding]) -> str:
    """Builds the paragraph for the notification.

    :param name: What was checked, e.g. the branch.
    :param findings: The findings, empty when the check itself failed.
    :return: HTML with the few tags Telegram allows.
    """
    if not findings:
        return f"<b>{html.escape(name)}</b>: Prüfung der Abhängigkeiten fehlgeschlagen\n"
    lines = "\n".join(f"• {html.escape(finding.describe())}" for finding in findings)
    return f"<b>{html.escape(name)}</b>: bekannte Lücken in Abhängigkeiten\n{lines}\n"


def audit(directory: Path) -> list[Finding]:
    """Runs pip-audit over the lock file of a checkout.

    :param directory: Folder with ``pyproject.toml`` and ``uv.lock``.
    :return: The findings.
    :raises subprocess.CalledProcessError: When the export or pip-audit failed.
    :raises ValueError: When its result cannot be read or leaves a package out.
    """
    with tempfile.TemporaryDirectory() as folder:
        requirements = Path(folder) / "requirements.txt"
        output = Path(folder) / "audit.json"
        # All groups: the development tools run in CI and on the developer's machine
        export = ["uv", "export", "--frozen", "--quiet", "--all-groups", "--no-emit-project"]
        export += ["--output-file", str(requirements)]
        subprocess.run(export, cwd=directory, check=True)
        command = ["uvx", PIP_AUDIT, "--requirement", str(requirements)]
        # The lock file already names every package with its hashes, so nothing has to be resolved
        command += ["--require-hashes", "--disable-pip", "--progress-spinner", "off"]
        command += ["--format", "json", "--output", str(output)]
        # A cache of its own: by default pip-audit takes ~/.cache and breaks off when others may
        # write there, as in the containers of the CI (#1343)
        command += ["--cache-dir", str(Path(folder) / "cache")]
        result = subprocess.run(command, check=False)
        # Exit code 1 means findings or a failure, only the output tells them apart
        if not output.is_file() or result.returncode not in (0, 1):
            raise subprocess.CalledProcessError(result.returncode, command)
        report = json.loads(output.read_text(encoding="utf-8"))
        findings = parse(report)
        # Ask the report, not the findings: ignored advisories also end pip-audit with 1
        if result.returncode and not any(package["vulns"] for package in report["dependencies"]):
            raise subprocess.CalledProcessError(result.returncode, command)
        return findings


def main() -> int:
    """Checks a checkout, prints the findings and writes the notification.

    :return: Exit code, 1 with findings or when the check failed.
    """
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("--directory", type=Path, default=Path(__file__).parent.parent)
    parser.add_argument("--name", default="uv.lock", help="what is checked, for the messages")
    parser.add_argument("--report", type=Path, help="append findings or the failure as HTML")
    options = parser.parse_args()

    try:
        findings = audit(options.directory)
    except (subprocess.CalledProcessError, ValueError) as error:
        print(f"{options.name}: Prüfung fehlgeschlagen: {error}", file=sys.stderr)
        findings = []
    else:
        if not findings:
            print(f"{options.name}: keine bekannten Lücken")
            return 0
    for finding in findings:
        print(f"{options.name}: {finding.describe()}")
    if options.report:
        with options.report.open("a", encoding="utf-8") as report:
            report.write(message(options.name, findings))
    return 1


if __name__ == "__main__":
    sys.exit(main())
