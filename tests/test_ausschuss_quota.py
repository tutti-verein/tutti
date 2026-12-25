# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the storage of committee documents in the quota (#592): booking and recount."""

import uuid

import pytest
from sqlalchemy.orm import Session

from tests.factories import make_committee_meeting, make_group, make_user
from tests.test_accounts import second_account
from tutti.config import Settings
from tutti.filestore import file_store
from tutti.models import AttachmentKind, CommitteeDocument, Group, QuotaMetric
from tutti.modules.ausschuss import documents
from tutti.quotas.reconcile import refresh_storage, storage_total
from tutti.quotas.usage import QuotaExceededError, current


@pytest.fixture
def group(db_session: Session) -> Group:
    """Creates a group of the default account.

    :param db_session: Database session of the test.
    :return: The group.
    """
    return make_group(db_session, "ausschuss")


FILE_BYTES = 1500
PREVIEW_BYTES = 300


def add_document(db: Session, group: Group) -> CommitteeDocument:
    """Stores a document with a preview on a new meeting, through the session.

    :param db: Database session, committed at the end.
    :param group: The group.
    :return: The new document.
    """
    meeting = make_committee_meeting(db, group)
    document = CommitteeDocument(
        id=uuid.uuid4(),
        group_id=group.id,
        meeting_id=meeting.id,
        kind=AttachmentKind.DOCUMENT,
        filename="angebot.pdf",
        stored_name=f"{uuid.uuid4().hex}.pdf",
        preview_stored_name=f"{uuid.uuid4().hex}.jpg",
        content_type="application/pdf",
        size_bytes=FILE_BYTES,
        preview_size_bytes=PREVIEW_BYTES,
        sha256="0" * 64,
    )
    db.add(document)
    db.commit()
    return document


def test_a_document_counts_towards_the_storage_of_the_account(
    db_session: Session, group: Group
) -> None:
    """File and preview are booked on insert and given back on delete."""
    before = current(db_session, group.account_id, QuotaMetric.STORAGE)

    document = add_document(db_session, group)

    assert current(db_session, group.account_id, QuotaMetric.STORAGE) == (
        before + FILE_BYTES + PREVIEW_BYTES
    )
    db_session.delete(document)
    db_session.commit()
    assert current(db_session, group.account_id, QuotaMetric.STORAGE) == before


def test_the_nightly_recount_includes_committee_documents(
    db_session: Session, settings: Settings, group: Group
) -> None:
    """``storage_total`` counts the documents, so ``refresh_storage`` does not book them away."""
    store = file_store(settings)
    empty = storage_total(db_session, store, group.account_id)

    add_document(db_session, group)

    assert storage_total(db_session, store, group.account_id) == (
        empty + FILE_BYTES + PREVIEW_BYTES
    )
    assert refresh_storage(db_session, store, group.account_id) == 0


def test_another_account_does_not_count_the_documents(db_session: Session, group: Group) -> None:
    """The recount of an account sums only the documents of its own groups."""
    account = second_account(db_session, make_user(db_session, "Besitzerin"), "Andere")
    other = make_group(db_session, "andere", "Andere Gruppe", account)
    before = storage_total(db_session, None, other.account_id)  # type: ignore[arg-type]

    add_document(db_session, group)

    assert storage_total(db_session, None, other.account_id) == before  # type: ignore[arg-type]


def test_a_full_account_is_refused_before_anything_is_written(
    db_session: Session, settings: Settings, group: Group, monkeypatch: pytest.MonkeyPatch
) -> None:
    """No preview is drawn, no file is stored and nobody waits for the counter (#1227)."""
    group.account.quota_overrides = {"storage": 1}
    add_document(db_session, group)
    monkeypatch.setattr(documents, "prepare_file", lambda *args: pytest.fail("prepared"))
    full = settings.model_copy(update={"quotas_enabled": True})

    with pytest.raises(QuotaExceededError):
        documents.store_file(
            db_session,
            full,
            group.id,
            uuid.uuid4(),
            AttachmentKind.DOCUMENT,
            b"0123456789",
            "a.pdf",
        )
