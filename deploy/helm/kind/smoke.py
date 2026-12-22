# SPDX-License-Identifier: AGPL-3.0-or-later
"""Smoke test of a Tutti installation in kind (#188), run by deploy/helm/kind/run.sh.

Runs inside a web pod (``kubectl exec -i … -- python - < smoke.py``) after the demo seed: it queues
one import job with a synthetic part and waits until a worker pod has processed it. So the test
covers the parts a single container never shows: the migration job ran, web and worker share the
database and the bucket, and the worker pod picks up a job a web pod queued. At the end it counts
the objects in the bucket. Exit code 0 on success, 1 with the reason otherwise.
"""

import io
import sys
import time

from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

import tutti.main  # noqa: F401 - registers the models and the mapper events of all modules
from tutti.config import get_settings
from tutti.db import make_engine
from tutti.filestore import s3_client
from tutti.models.group import Group, Membership
from tutti.models.import_job import ImportJob, ImportJobStatus
from tutti.modules.importer.service import create_job
from tutti.seed.samples import part_pdf

# Group of the demo seed the job belongs to
GROUP_SLUG = "beispielstadt"
# A job takes a few seconds; the first one also waits for the worker's poll interval
TIMEOUT_SECONDS = 180


def queue_job(factory: sessionmaker) -> object:
    """Queues an import of a synthetic two-page part for a member of the demo group.

    :param factory: Session factory of the installation.
    :return: Id of the new job.
    :raises SystemExit: When the demo group is missing (seed not run).
    """
    settings = get_settings()
    with factory() as db:
        group = db.scalar(select(Group).where(Group.slug == GROUP_SLUG))
        if group is None:
            sys.exit(f"Group {GROUP_SLUG} missing, did the seed run?")
        user_id = db.scalar(select(Membership.user_id).where(Membership.group_id == group.id))
        upload = io.BytesIO(part_pdf("Trompete in B 1", "Rauchtest im Cluster"))
        job = create_job(db, settings, group.id, user_id, "rauchtest.pdf", upload)
        return job.id


def wait_for(factory: sessionmaker, job_id: object) -> ImportJobStatus:
    """Waits until the job is done or failed.

    :param factory: Session factory of the installation.
    :param job_id: Id of the job.
    :return: The final status, or the last one seen after ``TIMEOUT_SECONDS``.
    """
    deadline = time.monotonic() + TIMEOUT_SECONDS
    status = ImportJobStatus.QUEUED
    while time.monotonic() < deadline:
        with factory() as db:
            status = db.scalar(select(ImportJob.status).where(ImportJob.id == job_id))
        if status in (ImportJobStatus.DONE, ImportJobStatus.FAILED):
            return status
        time.sleep(2)
    return status


def count_objects() -> int:
    """Counts the objects in the bucket of the installation (S3_BUCKET, S3_PREFIX).

    :return: Number of objects, the seed alone stores dozens of parts and photos.
    """
    settings = get_settings()
    client = s3_client(settings)
    paginator = client.get_paginator("list_objects_v2")
    total = 0
    for page in paginator.paginate(Bucket=settings.s3_bucket, Prefix=settings.s3_prefix):
        total += page.get("KeyCount", 0)
    return total


def main() -> int:
    """Runs the smoke test.

    :return: Exit code, 0 when the worker processed the job and the bucket holds files.
    """
    settings = get_settings()
    # make_engine, so the plain postgresql:// URI of the CloudNativePG Secret gets its driver
    engine = make_engine(settings.database_url)
    factory = sessionmaker(engine, expire_on_commit=False)
    job_id = queue_job(factory)
    print(f"Import job {job_id} queued, waiting for a worker pod")
    status = wait_for(factory, job_id)
    objects = count_objects()
    print(f"Job status: {status}, objects in the bucket: {objects}")
    engine.dispose()
    if status != ImportJobStatus.DONE:
        print("The worker did not finish the job", file=sys.stderr)
        return 1
    if objects == 0:
        print("The bucket is empty, the files did not go to S3", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
