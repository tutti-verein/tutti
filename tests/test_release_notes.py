# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for scripts/release_notes.sh: release notes grouped by label category (#659).

The script runs offline against a directory of cached API answers (RELEASE_NOTES_CACHE).
"""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "release_notes.sh"
SEP = "\x1f"
pytestmark = pytest.mark.skipif(shutil.which("jq") is None, reason="jq is not installed")


class Notes:
    """Result of one run: both lists, the warnings and the lookups made."""

    def __init__(self, forgejo: str, github: str, stderr: str, lookups: list[str]) -> None:
        """Stores the outputs.

        :param forgejo: Content of the forgejo list.
        :param github: Content of the github list.
        :param stderr: Warnings of the script.
        :param lookups: API lookups made, e.g. ``["pr-1", "issue-5"]``.
        """
        self.stdout = forgejo
        self.github = github
        self.stderr = stderr
        self.lookups = lookups


def run_notes(
    tmp_path: Path,
    changes: list[tuple[str, str]],
    prs: dict[int, dict] | None = None,
    issues: dict[int, dict] | None = None,
    style: str = "forgejo",
    merges: list[tuple[str, str]] | None = None,
) -> Notes:
    """Runs the script with cached API answers.

    :param tmp_path: Scratch directory of the test.
    :param changes: ``(hash, subject)`` pairs, the content of the changes file.
    :param prs: Pull request number to API object (``labels``, ``body``).
    :param issues: Issue number to API object.
    :param style: ``forgejo`` or ``github``, which list ends up in ``stdout`` (both are written).
    :param merges: ``(hash, subject)`` pairs of merge commits, passed as RELEASE_NOTES_MERGES.
    :return: Notes with ``stdout`` (the chosen list), ``github`` (always the github list),
        ``stderr`` and ``lookups``.
    """
    cache = tmp_path / "cache"
    cache.mkdir()
    for kind, objects in (("pr", prs or {}), ("issue", issues or {})):
        for number, data in objects.items():
            (cache / f"{kind}-{number}.json").write_text(json.dumps(data))
    changes_file = tmp_path / "changes.txt"
    changes_file.write_text("\n".join(f"{h}{SEP}{s}" for h, s in changes))
    out_f, out_g = tmp_path / "forgejo.md", tmp_path / "github.md"
    env = {"PATH": "/usr/bin:/bin:/usr/local/bin", "RELEASE_NOTES_CACHE": str(cache)}
    if merges is not None:
        merges_file = tmp_path / "merges.txt"
        merges_file.write_text("\n".join(f"{h}{SEP}{s}" for h, s in merges))
        env["RELEASE_NOTES_MERGES"] = str(merges_file)
    result = subprocess.run(
        ["sh", str(SCRIPT), str(changes_file), "https://forge.invalid", "o/r", "NO_TOKEN"]
        + [str(out_f), str(out_g)],
        capture_output=True,
        text=True,
        env=env,
        check=True,
    )
    log = cache / "fetched.log"
    lookups = log.read_text().split() if log.exists() else []
    forgejo, github = out_f.read_text(), out_g.read_text()
    return Notes(github if style == "github" else forgejo, github, result.stderr, lookups)


def labels(*names: str) -> list[dict]:
    """Builds the ``labels`` list of an API object.

    :param names: Label names.
    :return: Objects with a ``name`` each.
    """
    return [{"name": n} for n in names]


def test_groups_in_fixed_order_and_omits_empty_sections(tmp_path: Path) -> None:
    """Sections follow the fixed order, empty ones are omitted, entries keep their order."""
    result = run_notes(
        tmp_path,
        [
            ("a1", "Fix crash (#1)"),
            ("a2", "Add export (#2)"),
            ("a3", "Fix typo (#3)"),
            ("a4", "Harden login (#4)"),
        ],
        prs={
            1: {"labels": labels("Kind/Bug", "Priority/High"), "body": ""},
            2: {"labels": labels("Kind/Feature"), "body": ""},
            3: {"labels": labels("Kind/Bug"), "body": ""},
            4: {"labels": labels("Kind/Security", "Kind/Bug"), "body": ""},
        },
    )
    assert result.stdout == (
        "### 🔒 Security\n\n* Harden login (#4) (a4)\n\n"
        "### 🚀 Features\n\n* Add export (#2) (a2)\n\n"
        "### 🐛 Bug fixes\n\n* Fix crash (#1) (a1)\n* Fix typo (#3) (a3)\n"
    )
    assert result.stderr == ""


def test_issue_labels_are_the_fallback_and_breaking_wins(tmp_path: Path) -> None:
    """A PR without category takes the labels of its issue; Breaking beats Kind and carries text."""
    result = run_notes(
        tmp_path,
        [("b1", "Add thing (#10)"), ("b2", "Rename setting (#11)")],
        prs={
            10: {"labels": labels("claude/merge"), "body": "Fixes #5\n\n## Warum\n\nText."},
            11: {
                "labels": labels("Compat/Breaking", "Kind/Enhancement"),
                "body": (
                    "Fixes #6\n\n<!-- hint -->\n\n## Warum\n\n"
                    "The variable is renamed.\nSet NEW now.\n\n## Was\n\nMore."
                ),
            },
        },
        issues={5: {"labels": labels("Kind/Feature"), "body": "x"}, 6: {"labels": [], "body": ""}},
    )
    assert result.stdout == (
        "### 🚨 Breaking changes\n\n* Rename setting (#11) (b2)\n"
        "  The variable is renamed. Set NEW now.\n\n"
        "### 🚀 Features\n\n* Add thing (#10) (b1)\n"
    )


def test_breaking_description_falls_back_to_issue_and_is_capped(tmp_path: Path) -> None:
    """Without a PR description the issue's is used; long text is cut at 400 characters."""
    result = run_notes(
        tmp_path,
        [("c1", "Change API (#20)")],
        prs={20: {"labels": labels("Compat/Breaking"), "body": "Fixes #7"}},
        issues={7: {"labels": [], "body": "Fixes #7\n\n" + "word " * 200}},
    )
    lines = result.stdout.splitlines()
    assert lines[2] == "* Change API (#20) (c1)"
    assert lines[3].startswith("  word word")
    assert lines[3].endswith("…")
    assert len(lines[3]) <= 2 + 400


def test_unlabeled_and_pr_less_changes_go_to_other(tmp_path: Path) -> None:
    """A PR without category warns; a commit without PR number goes to Other quietly."""
    result = run_notes(
        tmp_path,
        [("d1", "Mystery change (#30)"), ("d2", "Direct commit"), ("d3", "Add x (#31)")],
        prs={30: {"labels": [], "body": ""}, 31: {"labels": labels("Kind/Feature"), "body": ""}},
    )
    assert result.stdout == (
        "### 🚀 Features\n\n* Add x (#31) (d3)\n\n"
        "### 🔧 Other\n\n* Mystery change (#30) (d1)\n* Direct commit (d2)\n"
    )
    assert result.stderr.startswith("::warning::release notes: 1 changes without category label")
    assert "\n  #30 Mystery change (#30)" in result.stderr
    assert "Direct commit" not in result.stderr


def test_unreachable_api_gives_the_flat_list(tmp_path: Path) -> None:
    """If no PR can be fetched the flat list comes out with a warning and exit 0."""
    result = run_notes(tmp_path, [("e1", "One (#40)"), ("e2", "Two (#41)")])
    assert result.stdout == "* One (#40) (e1)\n* Two (#41) (e2)\n"
    assert "::warning::" in result.stderr


def test_both_lists_come_from_one_run(tmp_path: Path) -> None:
    """One run writes both lists and queries every PR exactly once."""
    result = run_notes(
        tmp_path,
        [("h1", "Add z (#70)"), ("h2", "Fix w (#71)")],
        prs={
            70: {"labels": labels("Kind/Feature"), "body": ""},
            71: {"labels": labels("Kind/Bug"), "body": ""},
        },
    )
    assert (
        result.stdout
        == "### 🚀 Features\n\n* Add z (#70) (h1)\n\n### 🐛 Bug fixes\n\n* Fix w (#71) (h2)\n"
    )
    assert result.github == "### 🚀 Features\n\n* Add z\n\n### 🐛 Bug fixes\n\n* Fix w\n"
    assert result.lookups == ["pr-70", "pr-71"]


def test_gives_up_after_three_failed_lookups(tmp_path: Path) -> None:
    """With the API unreachable only the first 3 lookups are made; both lists are flat."""
    result = run_notes(tmp_path, [(f"i{n}", f"Change {n} (#{n})") for n in range(80, 86)])
    assert result.lookups == ["pr-80", "pr-81", "pr-82"]
    assert result.stdout.splitlines()[0] == "* Change 80 (#80) (i80)"
    assert result.github.splitlines()[-1] == "* Change 85"
    assert "no pull request could be fetched" in result.stderr


def test_issues_are_only_fetched_when_needed(tmp_path: Path) -> None:
    """A labeled PR needs no issue; so does a breaking PR whose body has a paragraph."""
    result = run_notes(
        tmp_path,
        [
            ("j1", "Add a (#90)"),
            ("j2", "Change b (#91)"),
            ("j3", "Change c (#92)"),
            ("j4", "Add d (#93)"),
        ],
        prs={
            90: {"labels": labels("Kind/Feature"), "body": "Fixes #1"},
            91: {"labels": labels("Compat/Breaking"), "body": "Fixes #2\n\nWhy text."},
            92: {"labels": labels("Compat/Breaking"), "body": "Fixes #3"},
            93: {"labels": [], "body": "Fixes #4"},
        },
        issues={
            3: {"labels": [], "body": "Issue text."},
            4: {"labels": labels("Kind/Feature"), "body": ""},
        },
    )
    assert result.lookups == ["pr-90", "pr-91", "pr-92", "issue-3", "pr-93", "issue-4"]
    assert "  Issue text." in result.stdout
    assert "  Issue text." not in result.github


def test_failed_lookups_are_not_reported_as_unlabeled(tmp_path: Path) -> None:
    """A PR whose fetch failed mid-run is named as failed, not as lacking a category label."""
    result = run_notes(
        tmp_path,
        [("k1", "Add e (#95)"), ("k2", "Lost (#96)"), ("k3", "Plain (#97)")],
        prs={95: {"labels": labels("Kind/Feature"), "body": ""}, 97: {"labels": [], "body": ""}},
    )
    assert "lookups failed" in result.stderr
    assert "\n  #96 Lost (#96)" in result.stderr
    unlabeled = result.stderr.split("without category label")[1]
    assert "#97" in unlabeled
    assert "#96" not in unlabeled
    assert "### 🔧 Other\n\n* Lost (#96) (k2)\n* Plain (#97) (k3)\n" in result.stdout


def test_github_style_drops_hash_and_pr_number(tmp_path: Path) -> None:
    """The GitHub variant has neither hashes nor Forgejo PR numbers, the grouping is the same."""
    result = run_notes(
        tmp_path,
        [("f1", "Add y (#50)")],
        prs={50: {"labels": labels("Kind/Feature"), "body": ""}},
        style="github",
    )
    assert result.stdout == "### 🚀 Features\n\n* Add y\n"


def test_wrong_call_exits_with_usage() -> None:
    """Too few arguments stop with status 2 and the usage."""
    result = subprocess.run(["sh", str(SCRIPT)], capture_output=True, text=True, check=False)
    assert result.returncode == 2
    assert "Usage" in result.stderr


def test_github_style_keeps_breaking_changes_to_titles(tmp_path: Path) -> None:
    """The public GitHub list never carries the internal paragraph of a breaking change."""
    result = run_notes(
        tmp_path,
        [("g1", "Drop old field (#60)")],
        prs={
            60: {"labels": labels("Compat/Breaking"), "body": "## Warum\n\nInternal reason text.\n"}
        },
        style="github",
    )
    assert result.stdout == "### 🚨 Breaking changes\n\n* Drop old field\n"


def test_categories_file_has_stable_keys_and_hashes(tmp_path: Path) -> None:
    """The optional seventh argument writes ``key, hash, subject`` per change (#682)."""
    cache = tmp_path / "cache"
    cache.mkdir()
    (cache / "pr-1.json").write_text(json.dumps({"labels": [{"name": "Kind/Bug"}], "body": ""}))
    changes_file = tmp_path / "changes.txt"
    (cache / "pr-2.json").write_text(
        json.dumps({"labels": [{"name": "Compat/Breaking"}], "body": "Why\n\nBecause."})
    )
    changes_file.write_text(f"abc{SEP}Fix a (#1)\nghi{SEP}Drop b (#2)\ndef{SEP}No pr\n")
    cats = tmp_path / "cats.txt"

    subprocess.run(
        ["sh", str(SCRIPT), str(changes_file), "https://forge.invalid", "o/r", "NO_TOKEN"]
        + [str(tmp_path / "f.md"), str(tmp_path / "g.md"), str(cats)],
        capture_output=True,
        env={"PATH": "/usr/bin:/bin:/usr/local/bin", "RELEASE_NOTES_CACHE": str(cache)},
        check=True,
    )

    assert cats.read_text().splitlines() == [
        f"bug{SEP}abc{SEP}Fix a (#1)",
        f"breaking{SEP}ghi{SEP}Drop b (#2)",
        f"other{SEP}def{SEP}No pr",
    ]


def test_flat_fallback_writes_no_categories_file(tmp_path: Path) -> None:
    """When no pull request can be fetched, no categories file is created."""
    cache = tmp_path / "cache"
    cache.mkdir()
    changes_file = tmp_path / "changes.txt"
    changes_file.write_text(f"abc{SEP}Fix a (#1)\n")
    cats = tmp_path / "cats.txt"

    subprocess.run(
        ["sh", str(SCRIPT), str(changes_file), "https://forge.invalid", "o/r", "NO_TOKEN"]
        + [str(tmp_path / "f.md"), str(tmp_path / "g.md"), str(cats)],
        capture_output=True,
        env={"PATH": "/usr/bin:/bin:/usr/local/bin", "RELEASE_NOTES_CACHE": str(cache)},
        check=True,
    )

    assert not cats.exists()


SERVER = "https://forge.invalid"


def test_squash_pr_with_release_notes_section_becomes_highlight(tmp_path: Path) -> None:
    """The section text stands before the categories, the PR stays in its category."""
    body = (
        "Fixes #5\n\n## Warum\n\nx\n\n## Release-Notes\n\nNeuer Export.\n* Punkt A\n\n"
        "## Geprüft\n\nok\n"
    )
    result = run_notes(
        tmp_path,
        [("a1", "Add export (#1)"), ("a2", "Fix typo (#2)")],
        prs={
            1: {"labels": labels("Kind/Feature"), "body": body},
            2: {"labels": labels("Kind/Bug"), "body": "## Warum\n\nx\n"},
        },
    )
    assert result.stdout == (
        "### ✨ Neu: Add export\n\nNeuer Export.\n* Punkt A\n\n"
        "### 🚀 Features\n\n* Add export (#1) (a1)\n\n"
        "### 🐛 Bug fixes\n\n* Fix typo (#2) (a2)\n"
    )
    assert "Release-Notes" not in result.stdout.split("### 🚀")[0].replace("Neu", "")


def test_module_merge_commit_gives_highlight_from_its_pr(tmp_path: Path) -> None:
    """A merge commit "Merge pull request" of a module is read, release merges are ignored."""
    body = "## Release-Notes\n\n<!-- Kommentar -->\nNeues Modul Protokolle.\n"
    result = run_notes(
        tmp_path,
        [("a1", "Add list (#1)")],
        prs={
            1: {"labels": labels("Kind/Feature"), "body": ""},
            9: {"title": "Add protocol module", "labels": [], "body": body},
            10: {"title": "Release 2026.12.10", "labels": [], "body": body},
        },
        merges=[
            ("m1", "Merge pull request 'Add protocol module' (#9) from module/x into develop"),
            ("m2", "Merge pull request 'Release 2026.12.10' (#10) from develop into main"),
            ("m3", "Merge develop into feature/x"),
        ],
    )
    head = "### ✨ Neu: Add protocol module\n\nNeues Modul Protokolle.\n\n### 🚀"
    assert result.stdout.startswith(head)
    assert "Release 2026" not in result.stdout
    assert "pr-10" not in result.lookups
    assert "Add protocol module" not in result.stdout.split("### 🚀")[1]


def test_pr_without_section_gives_no_highlight(tmp_path: Path) -> None:
    """No "## Release-Notes" section, an empty one or one with only a comment: no highlight."""
    result = run_notes(
        tmp_path,
        [("a1", "Add a (#1)"), ("a2", "Add b (#2)")],
        prs={
            1: {"labels": labels("Kind/Feature"), "body": "## Warum\n\nx\n"},
            2: {"labels": labels("Kind/Feature"), "body": "## Release-Notes\n\n<!-- leer -->\n"},
        },
    )
    assert "Neu" not in result.stdout


def test_github_highlight_has_no_numbers_or_forgejo_links(tmp_path: Path) -> None:
    """The public list drops "#<nr>", Forgejo URLs and "Fixes" lines."""
    body = (
        "## Release-Notes\n\n### Überblick\n\nSiehe #12 und [Doku]({s}/o/r/issues/3) "
        "oder {s}/o/r/pulls/4 (#5).\nFixes #7\n"
    ).replace("{s}", SERVER)
    result = run_notes(
        tmp_path,
        [("a1", "Add thing (#1)")],
        prs={1: {"labels": labels("Kind/Feature"), "body": body}},
        style="github",
    )
    head = "### ✨ Neu: Add thing\n\n**Überblick**\n\nSiehe und Doku oder .\n\n###"
    assert result.github.startswith(head)
    assert "#" not in result.github.split("### 🚀")[0].replace("### ✨", "").replace("###", "")
    assert SERVER not in result.github
