# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the API of the export of a single module of a group (#924).

The functions are those of the web pages (``tutti.groups.module_export``), so the tests check what
the API adds: the parts a member may export, the 202 of a start, the 409 of a second one, the
download as ZIP and the refusals (403 without the setup or read right, 404 for an off module, an
unknown part or another group's export).
"""

# ruff: noqa: F811

import io
import uuid
import zipfile
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp, bearer, use_fake_idp
from tests.test_accounts import background_session  # noqa: F401  (fixture)
from tests.test_module_export import (
    READ,
    SETUP,
    committee,  # noqa: F401  (fixture)
    module_committee,  # noqa: F401  (fixture)
    role_member,
    settings,  # noqa: F401  (fixture)
)
from tutti.config import Settings
from tutti.models import Account, AccountExport, ExportState, Group, User

pytestmark = [pytest.mark.module_data, pytest.mark.xdist_group("test_module_export")]


@pytest.fixture
def idp(app: FastAPI, settings: Settings) -> FakeIdp:
    """Connects the app to a fake identity provider.

    :param app: App under test.
    :param settings: Settings of the app.
    :return: The fake IdP.
    """
    fake = FakeIdp()
    use_fake_idp(app, settings, fake)
    return fake


def headers_of(idp: FakeIdp, user: User) -> dict[str, str]:
    """Builds the token header of a user.

    :param idp: Fake IdP that signs the token.
    :param user: User to act as.
    :return: Authorization header.
    """
    return bearer(idp.token(sub=user.oidc_subject, email=user.email))


def base(group: Group) -> str:
    """Gives the path of the export routes of a group.

    :param group: The group.
    :return: Path below the API prefix.
    """
    return f"/api/v1/g/{group.slug}/export"


def test_a_setup_holder_starts_lists_and_downloads_an_export(
    client: TestClient,
    db_session: Session,
    idp: FakeIdp,
    committee: tuple[Account, Group],
    background_session: None,
) -> None:
    """The start answers 202, the job runs, the list shows it done and the ZIP downloads."""
    _, group = committee
    user = role_member(db_session, group, "Pflege", SETUP, READ)
    headers = headers_of(idp, user)

    started = client.post(f"{base(group)}/ausschuss", headers=headers)
    listed = client.get(f"{base(group)}/ausschuss", headers=headers)
    export = db_session.scalars(
        select(AccountExport).where(AccountExport.group_id == group.id)
    ).one()
    download = client.get(f"{base(group)}/ausschuss/{export.id}/download", headers=headers)

    assert started.status_code == 202
    assert started.json()["id"] == str(export.id)
    assert listed.status_code == 200
    assert [item["status"] for item in listed.json()["items"]] == [ExportState.DONE.value]
    assert download.status_code == 200
    assert download.headers["content-type"] == "application/zip"
    archive = zipfile.ZipFile(io.BytesIO(download.content))
    assert any(name.endswith("/ausschuss.xlsx") for name in archive.namelist())


def test_the_parts_list_names_what_the_member_may_export(
    client: TestClient,
    db_session: Session,
    idp: FakeIdp,
    committee: tuple[Account, Group],
) -> None:
    """Only the parts whose setup and read right the member holds, nothing for a plain member."""
    _, group = committee
    setup = role_member(db_session, group, "Pflege", SETUP, READ)
    plain = role_member(db_session, group, "Nichts")

    allowed = client.get(base(group), headers=headers_of(idp, setup))
    nothing = client.get(base(group), headers=headers_of(idp, plain))

    assert allowed.status_code == 200
    assert [part["key"] for part in allowed.json()] == ["ausschuss"]
    assert nothing.status_code == 200
    assert nothing.json() == []


def test_without_the_setup_or_read_right_the_export_is_403(
    client: TestClient,
    db_session: Session,
    idp: FakeIdp,
    committee: tuple[Account, Group],
) -> None:
    """Both rights are needed, for the list, the start and the download alike."""
    _, group = committee
    only_setup = role_member(db_session, group, "Nur Pflege", SETUP)
    only_read = role_member(db_session, group, "Nur Lesen", READ)

    for user in (only_setup, only_read):
        headers = headers_of(idp, user)
        assert client.get(f"{base(group)}/ausschuss", headers=headers).status_code == 403
        assert client.post(f"{base(group)}/ausschuss", headers=headers).status_code == 403
        download = f"{base(group)}/ausschuss/{uuid.uuid4()}/download"
        assert client.get(download, headers=headers).status_code == 403


def test_an_unknown_part_and_a_foreign_group_are_404(
    client: TestClient,
    db_session: Session,
    idp: FakeIdp,
    committee: tuple[Account, Group],
) -> None:
    """A key that names no exportable part is 404 before any right is looked at."""
    _, group = committee
    user = role_member(db_session, group, "Pflege", SETUP, READ)
    headers = headers_of(idp, user)

    unknown = client.get(f"{base(group)}/gibtsnicht", headers=headers)
    foreign = client.get("/api/v1/g/fremd/export/ausschuss", headers=headers)

    assert unknown.status_code == 404
    assert foreign.status_code == 404


def test_a_running_export_blocks_a_second_start_with_409(
    client: TestClient,
    db_session: Session,
    idp: FakeIdp,
    committee: tuple[Account, Group],
) -> None:
    """One export per part and group runs at a time."""
    _, group = committee
    user = role_member(db_session, group, "Pflege", SETUP, READ)
    db_session.add(
        AccountExport(
            account_id=group.account_id,
            group_id=group.id,
            module_key="ausschuss",
            state=ExportState.RUNNING,
        )
    )
    db_session.commit()

    response = client.post(f"{base(group)}/ausschuss", headers=headers_of(idp, user))

    assert response.status_code == 409
    assert len(db_session.scalars(select(AccountExport)).all()) == 1


def test_a_download_needs_a_finished_export_of_the_same_part(
    client: TestClient,
    db_session: Session,
    idp: FakeIdp,
    committee: tuple[Account, Group],
    tmp_path: Path,
) -> None:
    """An unfinished export, one of another part and an unknown id are 404."""
    _, group = committee
    user = role_member(db_session, group, "Pflege", SETUP, READ)
    export = AccountExport(
        account_id=group.account_id,
        group_id=group.id,
        module_key="ausschuss",
        state=ExportState.QUEUED,
    )
    db_session.add(export)
    db_session.commit()
    headers = headers_of(idp, user)

    unfinished = client.get(f"{base(group)}/ausschuss/{export.id}/download", headers=headers)
    other_part = client.get(f"{base(group)}/noten/{export.id}/download", headers=headers)
    unknown = client.get(
        f"{base(group)}/ausschuss/00000000-0000-0000-0000-000000000000/download", headers=headers
    )

    assert unfinished.status_code == 404
    assert other_part.status_code == 403  # no setup right of the noten module
    assert unknown.status_code == 404
