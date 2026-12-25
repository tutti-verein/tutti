# SPDX-License-Identifier: AGPL-3.0-or-later
"""Checks the tree that the export publishes on GitHub (#304).

Each release goes to GitHub as one commit with the files of `main`, minus the paths in
`.forgejo/export-exclude`. These tests make sure the list is right and that nothing internal
slips into the rest: every excluded path exists, no exported file points to an excluded one, and
no exported file contains a term from `.forgejo/internal-terms.txt`. Every host in a URL and
every domain of an e-mail address must be public, the project's own or reserved for examples: a
new public host is added to the list below on purpose, an address of one's own server or mailbox
never is. Both lists in `.forgejo/` are excluded themselves, so on GitHub the tests are skipped.
"""

import re
import subprocess
from pathlib import Path

import pytest

REPOSITORY_ROOT = Path(__file__).parent.parent
EXCLUDE_LIST = REPOSITORY_ROOT / ".forgejo" / "export-exclude"
TERMS_LIST = REPOSITORY_ROOT / ".forgejo" / "internal-terms.txt"
# Text files above this size are data (schemas, lock files), still read, but capped for speed
MAX_TEXT_BYTES = 5_000_000
# Folders that tools create in a checkout without git; never part of the archive
GENERATED_DIRECTORIES = {
    ".git",
    ".venv",
    "__pycache__",
    ".pytest_cache",
    ".ruff_cache",
    ".data",
    "node_modules",
}
# Local files that never reach the archive the CI unpacks, but may lie in a working tree
LOCAL_FILE_NAMES = re.compile(r"\.env|\.env(\..+)?\.local|secrets\.env")
# Files that name excluded paths without linking to them: ignore lists and this test
MAY_NAME_EXCLUDED = {".gitignore", ".dockerignore", "tests/test_public_tree.py"}

# Public services the code, the docs or the dependencies talk about
PUBLIC_HOSTS = frozenset(
    {
        "claude.ai",
        "cloudnative-pg.github.io",
        "cloudnative-pg.io",
        "docs.astral.sh",
        "editorconfig.org",
        "files.pythonhosted.org",
        "forscore.co",
        "fsf.org",
        "github.com",
        "graph.microsoft.com",
        "gravatar.com",
        "hub.docker.com",
        "keda.sh",
        "kedacore.github.io",
        "kind.sigs.k8s.io",
        "login.microsoftonline.com",
        "modelcontextprotocol.io",
        "online.gema.de",
        "pypi.org",
        "scripts.sil.org",
        "sts.windows.net",
        "www.gnu.org",
        "www.gravatar.com",
        "www.iso20022.org",
        "www.steinberg.net",
        "www.w3.org",
    }
)
# The project's own public domain, with every subdomain
OWN_DOMAIN = "tutti-verein.app"
# Reserved for examples and tests (RFC 2606, RFC 6761) or local to the machine
RESERVED_SUFFIXES = (".example", ".test", ".invalid", ".local", ".localhost")
RESERVED_HOSTS = frozenset({"example.org", "example.com", "example.net", "localhost"})
# Hosts are not checked in vendored code with its own licence and in drawings
HOST_CHECK_SKIPS = ("src/tutti/static/vendor/",)
HOST_CHECK_SKIP_SUFFIXES = (".svg",)

URL = re.compile(r"https?://([A-Za-z0-9.-]+)")
EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@([A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,})")
IP_ADDRESS = re.compile(r"\d{1,3}(?:\.\d{1,3}){3}")

if not EXCLUDE_LIST.is_file():
    pytest.skip("no export list, this is the public tree", allow_module_level=True)


def list_entries(path: Path) -> list[str]:
    """Reads a list file: one entry per line, blank lines and lines starting with # ignored.

    :param path: The list file.
    :return: The entries in their order.
    """
    lines = (line.strip() for line in path.read_text(encoding="utf-8").splitlines())
    return [line for line in lines if line and not line.startswith("#")]


def tracked_files() -> list[str]:
    """Lists the files of the repository, as paths relative to its root.

    Uses ``git ls-files``. The CI unpacks a source archive without ``.git``; there every file
    counts except the folders that tools create during the run.

    :return: The paths, sorted.
    """
    try:
        result = subprocess.run(
            ["git", "ls-files", "-z"],
            cwd=REPOSITORY_ROOT,
            capture_output=True,
            check=True,
        )
    except (OSError, subprocess.CalledProcessError):
        return sorted(
            path.relative_to(REPOSITORY_ROOT).as_posix()
            for path in REPOSITORY_ROOT.rglob("*")
            if path.is_file()
            and not GENERATED_DIRECTORIES.intersection(path.relative_to(REPOSITORY_ROOT).parts)
            and path.name != "build_info.json"
            and not LOCAL_FILE_NAMES.fullmatch(path.name)
        )
    return sorted(path for path in result.stdout.decode().split("\0") if path)


def is_excluded(path: str, entries: list[str]) -> bool:
    """Tells whether the export leaves a file out: it is an entry or lies below one.

    :param path: Path of a tracked file.
    :param entries: The entries of the export list.
    :return: True when the file is not exported.
    """
    return any(path == entry or path.startswith(f"{entry}/") for entry in entries)


def exported_texts() -> list[tuple[str, str]]:
    """Reads every exported file that is text.

    :return: Pairs of path and content; binary files are left out.
    """
    entries = list_entries(EXCLUDE_LIST)
    texts = []
    for path in tracked_files():
        if is_excluded(path, entries):
            continue
        data = (REPOSITORY_ROOT / path).read_bytes()[:MAX_TEXT_BYTES]
        try:
            texts.append((path, data.decode("utf-8")))
        except UnicodeDecodeError:
            continue
    return texts


def parse_term(entry: str) -> tuple[re.Pattern[str], set[str]]:
    """Splits a line of the terms list into the pattern and the files that may contain it.

    :param entry: A line like ``term`` or ``term  !NOTICE !other/file``.
    :return: The case-insensitive pattern and the allowed paths.
    """
    term, *exceptions = entry.split()
    return re.compile(term, re.IGNORECASE), {item.removeprefix("!") for item in exceptions}


def allowed_host(host: str) -> bool:
    """Tells whether a host or mail domain may appear in the public tree.

    :param host: Host of a URL or domain of an address, any case.
    :return: True for public services, the own domain, reserved and local names.
    """
    host = host.lower().rstrip(".")
    if "." not in host or IP_ADDRESS.fullmatch(host):
        # Single labels ("testserver", "db") and literal addresses in tests and examples
        return True
    return (
        host in PUBLIC_HOSTS
        or host in RESERVED_HOSTS
        or host == OWN_DOMAIN
        or host.endswith(("." + OWN_DOMAIN, *RESERVED_SUFFIXES))
        or any(host.endswith("." + reserved) for reserved in RESERVED_HOSTS)
    )


@pytest.mark.parametrize("entry", list_entries(EXCLUDE_LIST))
def test_every_excluded_path_exists(entry: str) -> None:
    """A typo in the list would export the file it means, so each entry must match."""
    assert not set(entry) & set("*?[]!:"), "only plain paths, the export reads them literally"
    assert any(is_excluded(path, [entry]) for path in tracked_files()), entry


def test_no_exported_file_points_to_an_excluded_one() -> None:
    """A link to a file that GitHub does not have is broken there and names internal documents."""
    entries = list_entries(EXCLUDE_LIST)
    needles = [Path(entry).name if Path(entry).suffix else f"{entry}/" for entry in entries]
    found = [
        f"{path}:{number}: {needle}"
        for path, text in exported_texts()
        if path not in MAY_NAME_EXCLUDED
        for number, line in enumerate(text.splitlines(), start=1)
        for needle in needles
        if needle in line
    ]
    assert found == []


def test_no_exported_file_names_internal_terms() -> None:
    """Own domains, names, stacks and real clubs stay out of the public tree."""
    rules = [parse_term(entry) for entry in list_entries(TERMS_LIST)]
    found = [
        f"{path}:{number}: {pattern.pattern}"
        for path, text in exported_texts()
        for number, line in enumerate(text.splitlines(), start=1)
        for pattern, allowed_in in rules
        if path not in allowed_in and pattern.search(line)
    ]
    assert found == []


def test_no_exported_file_points_at_private_hosts() -> None:
    """Every URL host and mail domain in the public tree is public, own or reserved."""
    found = [
        f"{path}:{text.count(chr(10), 0, match.start()) + 1}: {match.group(1)}"
        for path, text in exported_texts()
        if not path.startswith(HOST_CHECK_SKIPS) and not path.endswith(HOST_CHECK_SKIP_SUFFIXES)
        for pattern in (URL, EMAIL)
        for match in pattern.finditer(text)
        if not allowed_host(match.group(1))
    ]
    assert found == [], "hosts outside PUBLIC_HOSTS in tests/test_public_tree.py"


def test_the_host_check_refuses_an_unknown_host() -> None:
    """A host of a private server is not allowed, a reserved or public one is."""
    assert not allowed_host("git.private-server.de")
    assert not allowed_host("forge.internal.example-company.com")
    assert allowed_host("noten.beispielstadt.example")
    assert allowed_host("demo.tutti-verein.app")
    assert allowed_host("auth.example.org")
    assert allowed_host("127.0.0.1")
