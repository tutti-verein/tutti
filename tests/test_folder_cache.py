# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for building Meine Mappe into files: memory, cache hits, new parts, expiry."""

import os
import random
import time
import tracemalloc
from pathlib import Path

import pymupdf
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.factories import add_piece_entry, make_score_set, make_setlist
from tests.helpers import log_in
from tests.test_my_folder import (  # noqa: F401 - pytest fixtures shared with the folder tests
    add_part,
    group,
    setlist,
    trumpeter,
)
from tutti.config import Settings
from tutti.models import Group, Membership, ScoreFile, ScoreSet, Setlist, User
from tutti.modules.noten.folder.service import (
    cached_folder,
    folder_cache_directory,
    plan_folder,
    purge_folder_cache,
)
from tutti.storage import score_set_directory


def _cache_files(settings: Settings, setlist: Setlist) -> list[Path]:  # noqa: F811
    """Lists the built folders of the setlist's group.

    :param settings: Settings holding the data directory.
    :param setlist: The setlist.
    :return: Files in the cache directory, without unfinished builds.
    """
    directory = folder_cache_directory(settings.data_dir, setlist.group_id)
    return sorted(p for p in directory.glob("*") if not p.name.startswith("."))


@pytest.mark.parametrize("fmt", ["pdf", "zip"])
def test_second_download_comes_from_the_cache(
    client: TestClient,
    settings: Settings,
    trumpeter: User,  # noqa: F811
    setlist: Setlist,  # noqa: F811
    fmt: str,
) -> None:
    log_in(client, trumpeter, settings)
    url = f"/g/beispiel/folder/{setlist.id}/download?format={fmt}"

    first = client.get(url)
    built = _cache_files(settings, setlist)
    # Remove the parts: a second build would now fail with 404, a hit does not need them
    for part in (settings.data_dir / str(setlist.group_id)).rglob("Trompete_in_B-*.pdf"):
        part.unlink()
    second = client.get(url)

    assert first.status_code == second.status_code == 200
    assert second.content == first.content
    assert len(built) == 1 and built[0].suffix == f".{fmt}"
    assert _cache_files(settings, setlist) == built


def test_changed_part_builds_a_new_folder(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    trumpeter: User,  # noqa: F811
    setlist: Setlist,  # noqa: F811
) -> None:
    log_in(client, trumpeter, settings)
    url = f"/g/beispiel/folder/{setlist.id}/download"
    client.get(url)
    waltz = setlist.entries[2].score_set
    add_part(db_session, settings, waltz, "Trompete in B", 2, 1)
    db_session.refresh(waltz)

    response = client.get(url)

    assert response.status_code == 200
    assert len(_cache_files(settings, setlist)) == 2


def test_unused_folders_expire(tmp_path: Path) -> None:
    old, fresh = tmp_path / "old.pdf", tmp_path / "fresh.pdf"
    old.write_bytes(b"x")
    fresh.write_bytes(b"x")
    four_days_ago = time.time() - 4 * 24 * 60 * 60
    os.utime(old, (four_days_ago, four_days_ago))

    assert purge_folder_cache(tmp_path) == 1
    assert not old.exists() and fresh.exists()


def noisy_pdf(seed: int) -> bytes:
    """Builds a one-page PDF holding a 1.5 MB image of noise, which does not compress.

    :param seed: Makes every file different.
    :return: Content of the PDF.
    """
    width, height = 800, 640
    samples = random.Random(seed).randbytes(width * height * 3)
    document = pymupdf.open()
    page = document.new_page()
    page.insert_image(page.rect, pixmap=pymupdf.Pixmap(pymupdf.csRGB, width, height, samples, 0))
    return document.tobytes()


@pytest.mark.parametrize("fmt", ["zip", "pdf"])
def test_large_folder_is_built_with_little_memory(
    db_session: Session,
    settings: Settings,
    group: Group,  # noqa: F811
    trumpeter: User,  # noqa: F811
    fmt: str,
) -> None:
    """20 parts of 1.5 MB: no copy of the folder on the Python heap, neither PDF nor ZIP."""
    big = make_setlist(db_session, group, "Großes Konzert")
    for number in range(1, 21):
        score_set = make_score_set(
            db_session, group, f"Stück {number}", archive_number=f"B-{number}"
        )
        part = add_part(db_session, settings, score_set, "Trompete in B", 2, 1)
        stored = score_set_directory(settings.data_dir, group.id, score_set.id) / part.stored_name
        stored.write_bytes(noisy_pdf(number))
        add_piece_entry(db_session, big, score_set)
    db_session.refresh(big)
    membership = db_session.scalar(select(Membership).where(Membership.user_id == trumpeter.id))
    plan = plan_folder(big, membership.instruments)

    def path_of(score_set: ScoreSet, score_file: ScoreFile) -> Path:
        """Maps a part to its stored file.

        :param score_set: Score set of the part.
        :param score_file: The part.
        :return: Its path.
        """
        return (
            score_set_directory(settings.data_dir, group.id, score_set.id) / score_file.stored_name
        )

    tracemalloc.start()
    built = cached_folder(plan, fmt, tmp_cache(settings, group), path_of)
    _, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()

    size = built.stat().st_size
    assert len(plan.available) == 20
    assert size > 25 * 1024 * 1024
    # The Python side never holds the folder: the ZIP is copied in chunks, the PDF is merged by
    # PyMuPDF outside the Python heap and written straight to the file
    assert peak < 4 * 1024 * 1024


def tmp_cache(settings: Settings, group: Group) -> Path:  # noqa: F811
    """Cache directory of the group.

    :param settings: Settings holding the data directory.
    :param group: The group.
    :return: Its folder cache.
    """
    return folder_cache_directory(settings.data_dir, group.id)


def test_download_can_be_resumed_with_a_range(
    client: TestClient,
    settings: Settings,
    trumpeter: User,  # noqa: F811
    setlist: Setlist,  # noqa: F811
) -> None:
    log_in(client, trumpeter, settings)
    url = f"/g/beispiel/folder/{setlist.id}/download"
    whole = client.get(url)

    rest = client.get(url, headers={"Range": "bytes=10-"})

    assert whole.headers["content-length"] == str(len(whole.content))
    assert rest.status_code == 206
    assert rest.content == whole.content[10:]
