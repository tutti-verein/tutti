# SPDX-License-Identifier: AGPL-3.0-or-later
"""Version and changelog of the running build, shown in the sidebar and the app administration.

The build workflow writes ``build_info.json`` next to this module before it builds the image:
version (``YYYY.MM.N`` on main, ``develop-<sha>`` on develop), commit, build time, the previous
release tag and the commits since that tag, each with the category key of the release notes
when the build knows it (#682). The file is not in Git; without it (local runs,
tests) the app shows a development build without changes. Nothing here reaches the network, the
changelog of the version is read from the image, only the link to the full one points to the
source repository.
"""

import json
import logging
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from urllib.parse import urlsplit

from tutti.i18n import N_

logger = logging.getLogger(__name__)

BUILD_INFO_PATH = Path(__file__).with_name("build_info.json")
# Shown when the build carries no version, e.g. a local checkout
DEVELOPMENT_VERSION = N_("Entwicklungsstand")
# Release stage of the project, shown next to the version in the sidebar and in the release
# notes of the public release workflow (.github/workflows/release.yaml reads this line with sed,
# keep it on one line in this form). Empty once Tutti is stable.
RELEASE_STAGE = "Beta"
# Release line, the image tag "v<number>" next to YYYY.MM.N (#1333). Goes up by one with every
# release that breaks something (API, settings, work by hand during the update), so installations
# on "v1" stop before it. Both release workflows read this line with sed, keep it in this form;
# scripts/release_line.py checks it on every pull request to main.
RELEASE_LINE = 1
# Categories of the changelog in display order, the stable keys of scripts/release_notes.sh
# (#682; the table there is the only place that maps labels to categories, a test compares the
# keys). "other" collects changes without label and keys this version does not know.
CATEGORY_ORDER = (
    "breaking",
    "security",
    "feature",
    "enhancement",
    "bug",
    "documentation",
    "testing",
    "other",
)
OTHER_CATEGORY = "other"
# Icon per key, shown before the heading in the changelog (#747); mirrors the icon column of the
# table in scripts/release_notes.sh, tests/test_build_info.py compares both.
CATEGORY_ICONS = {
    "breaking": "🚨",
    "security": "🔒",
    "feature": "🚀",
    "enhancement": "🌟",
    "bug": "🐛",
    "documentation": "📚",
    "testing": "🧪",
    OTHER_CATEGORY: "🔧",
}
# Display names, German is the source language; the template translates them
CATEGORY_TITLES = {
    "breaking": N_("Brechende Änderungen"),
    "security": N_("Sicherheit"),
    "feature": N_("Neue Funktionen"),
    "enhancement": N_("Verbesserungen"),
    "bug": N_("Fehlerbehebungen"),
    "documentation": N_("Dokumentation"),
    "testing": N_("Tests"),
    OTHER_CATEGORY: N_("Sonstiges"),
}


@dataclass(frozen=True)
class Change:
    """One commit of the changelog.

    :param subject: Subject line of the commit, as the release notes list it.
    :param commit: Short hash of the commit, empty in the public image, whose release commit
        stands for many internal commits; the changelog then shows no commit link.
    :param category: Stable key of the release-notes category (``feature``, ``bug`` …), None
        when the build carries no categories (older builds, failed lookup).
    """

    subject: str
    commit: str
    category: str | None = None


@dataclass(frozen=True)
class ChangeGroup:
    """The changes of one category, as the changelog shows them under one heading.

    :param key: Stable category key from ``CATEGORY_ORDER``.
    :param title: German heading, translated by the template.
    :param changes: Changes of the category in the order of the build.
    :param icon: Emoji shown before the heading, the same as in the release notes.
    """

    key: str
    title: str
    changes: tuple[Change, ...]
    icon: str = ""


@dataclass(frozen=True)
class BuildInfo:
    """What the running build knows about itself.

    :param version: Version of the build, empty for a development build.
    :param revision: Full commit hash, empty when unknown.
    :param created: Build time as ISO 8601 text, empty when unknown.
    :param previous_tag: Release the changes are counted from, empty for the first release.
    :param changes: Commits since ``previous_tag``, newest first.
    """

    version: str = ""
    revision: str = ""
    created: str = ""
    previous_tag: str = ""
    changes: tuple[Change, ...] = field(default_factory=tuple)

    @property
    def label(self) -> str:
        """Names the version for the interface.

        :return: The version, or a German placeholder for a development build.
        """
        return self.version or DEVELOPMENT_VERSION

    @property
    def groups(self) -> tuple[ChangeGroup, ...]:
        """Groups the changes by category in the order of the release notes.

        Empty categories are left out. A change without category, or with a key this version
        does not know, goes to "other". Without any category in the build (older builds) the
        result is empty and the caller shows ``changes`` as a flat list.

        :return: The groups, or an empty tuple for a build without categories.
        """
        if not any(change.category for change in self.changes):
            return ()
        buckets: dict[str, list[Change]] = {key: [] for key in CATEGORY_ORDER}
        for change in self.changes:
            key = change.category if change.category in buckets else OTHER_CATEGORY
            buckets[key].append(change)
        return tuple(
            ChangeGroup(key, CATEGORY_TITLES[key], tuple(buckets[key]), CATEGORY_ICONS[key])
            for key in CATEGORY_ORDER
            if buckets[key]
        )

    @property
    def is_release(self) -> bool:
        """Tells whether this build is a release of main, which has a release page.

        :return: True for versions in the release scheme, False for develop and local builds.
        """
        return bool(self.version) and not self.version.startswith("develop")


def parse_build_info(raw: object) -> BuildInfo:
    """Turns the decoded JSON of the workflow into a ``BuildInfo``, ignoring malformed parts.

    :param raw: Decoded content of ``build_info.json``.
    :return: The build information; anything that is not text is left empty.
    """
    if not isinstance(raw, dict):
        return BuildInfo()

    def text(key: str) -> str:
        """Reads one text field of the file.

        :param key: Name of the field.
        :return: The trimmed text, or an empty string when the field is missing or not text.
        """
        value = raw.get(key)
        return value.strip() if isinstance(value, str) else ""

    changes = []
    for entry in raw.get("changes") or []:
        if not isinstance(entry, dict):
            continue
        subject, commit = entry.get("subject"), entry.get("commit")
        category = entry.get("category")
        if isinstance(subject, str) and subject.strip():
            changes.append(
                Change(
                    subject.strip(),
                    commit if isinstance(commit, str) else "",
                    (category.strip() or None) if isinstance(category, str) else None,
                )
            )
    return BuildInfo(
        version=text("version"),
        revision=text("revision"),
        created=text("created"),
        previous_tag=text("previous_tag"),
        changes=tuple(changes),
    )


@lru_cache
def build_info(path: Path = BUILD_INFO_PATH) -> BuildInfo:
    """Reads the build information once per process.

    :param path: File the workflow wrote, the one next to this module by default.
    :return: The build information, empty when the file is missing or unreadable.
    """
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return BuildInfo()
    except (OSError, ValueError) as error:
        logger.warning("Build information unreadable: %r", error)
        return BuildInfo()
    return parse_build_info(raw)


def changelog_url(source_url: str, info: BuildInfo) -> str | None:
    """Links to the full changelog in the source repository.

    :param source_url: ``SOURCE_URL`` of the installation, the repository the image comes from.
    :param info: Build information of the running build.
    :return: The release page of this version, the list of releases for other builds, or None
        without a source URL.
    """
    if not source_url:
        return None
    base = source_url.rstrip("/")
    if info.is_release:
        return f"{base}/releases/tag/{info.version}"
    return f"{base}/releases"


def commit_url(source_url: str, commit: str) -> str | None:
    """Links to one commit in the source repository.

    :param source_url: ``SOURCE_URL`` of the installation.
    :param commit: Commit hash, short or full.
    :return: The address, or None without source URL or hash.
    """
    if not source_url or not commit:
        return None
    return f"{source_url.rstrip('/')}/commit/{commit}"


def license_url(source_url: str) -> str | None:
    """Links to the licence text in the source repository.

    Forgejo and GitHub name the path to a file differently; the public image points to
    GitHub, an image built on Forgejo to Forgejo.

    :param source_url: ``SOURCE_URL`` of the installation.
    :return: The address of ``LICENSE`` on main, or None without source URL.
    """
    if not source_url:
        return None
    base = source_url.rstrip("/")
    if urlsplit(base).hostname == "github.com":
        return f"{base}/blob/main/LICENSE"
    return f"{base}/src/branch/main/LICENSE"
