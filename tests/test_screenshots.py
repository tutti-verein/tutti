# SPDX-License-Identifier: AGPL-3.0-or-later
"""Checks that docs/screenshots/ and the motif list of scripts/screenshots.py agree.

No browser is needed: the test only compares file names, so a new motif without a picture, a
stale picture without a motif and a broken image link in the README fail fast.
"""

import importlib.util
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SHOTS = ROOT / "docs" / "screenshots"


def load_script():
    """Imports scripts/screenshots.py without running it.

    :return: The loaded module.
    """
    spec = importlib.util.spec_from_file_location(
        "screenshots_script", ROOT / "scripts" / "screenshots.py"
    )
    module = importlib.util.module_from_spec(spec)
    # dataclasses resolve string annotations through sys.modules
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_every_file_is_a_motif_and_every_motif_has_a_file():
    """Pictures and motifs match one to one."""
    files = {path.name for path in SHOTS.glob("*.png")}
    assert files == load_script().expected_files()


def test_images_linked_in_the_readme_exist():
    """Every docs/screenshots/ image the README shows is in the repository."""
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    links = re.findall(r"\]\((docs/screenshots/[^)\s]+)\)", readme)
    assert links
    assert [link for link in links if not (ROOT / link).is_file()] == []


def test_unknown_motif_ends_with_system_exit():
    """A misspelled ``--only`` name stops the script before anything starts."""
    script = load_script()
    with pytest.raises(SystemExit, match="Unknown motif nope"):
        script.select_motifs(["nope"])
    assert {m.name for m in script.select_motifs(["noten"])} == {"noten"}


def test_database_url_helpers_keep_credentials_and_server():
    """``admin_url`` and ``with_database`` only change the database name."""
    script = load_script()
    url = "postgresql+psycopg://user:pw@db.example:5432/tutti_test"
    assert script.admin_url(url) == "postgresql+psycopg://user:pw@db.example:5432/postgres"
    assert (
        script.with_database(url, "shots") == "postgresql+psycopg://user:pw@db.example:5432/shots"
    )


def test_error_output_hides_database_urls():
    """The tail of a failed command never shows credentials."""
    script = load_script()
    text = "boom\nconnect postgresql+psycopg://user:secret@db:5432/x failed"
    assert "secret" not in script.tail(text)


def test_app_environment_is_explicit(monkeypatch, tmp_path):
    """Run-defining values are set and the caller's environment is not inherited."""
    monkeypatch.setenv("VALKEY_URL", "redis://elsewhere")
    monkeypatch.setenv("DEMO_MODE", "true")
    env = load_script().app_environment("postgresql://u:p@h/d", tmp_path, 1234)
    assert (env["VALKEY_URL"], env["DEMO_MODE"], env["STORAGE_BACKEND"]) == ("", "false", "local")
    assert env["METRICS_ENABLED"] == "false"
