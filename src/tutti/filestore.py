# SPDX-License-Identifier: AGPL-3.0-or-later
"""Where uploaded files live: the local ``DATA_DIR`` or an S3-compatible object store.

Every file has a key, a relative path with ``/`` such as ``<group_id>/<score_set_id>/<name>.pdf``.
The keys are the same in both backends, so moving from local disk to S3 is a copy of the tree.
``STORAGE_BACKEND`` picks the backend: ``local`` (default, self-hosting) or ``s3`` (several
instances share one store). Code never builds paths below ``DATA_DIR`` for stored files, it asks
``file_store(settings)``.

Files are written complete or not at all: callers prepare them in ``staging_directory`` and hand
the finished file to ``save``. Reading goes through ``local_path`` (libraries such as PyMuPDF need
a file) or ``response`` (downloads, with ``Range`` for both backends). The S3 backend keeps
downloaded files in a cache below ``DATA_DIR``; it checks the ETag on every use, so a replaced
object is never served stale.

``DATA_DIR`` stays in use with S3 for what belongs to one instance only: staging, the read cache
and the caches below ``<group_id>/cache/`` (folders of ``modules/noten/folder``, parts with
metadata of ``modules/noten/delivery``).
"""

import errno
import hashlib
import os
import shutil
import time
import uuid
from collections.abc import Iterator
from contextlib import AbstractContextManager, contextmanager, suppress
from pathlib import Path
from typing import Protocol
from urllib.parse import quote

from fastapi import Request, status
from fastapi.responses import FileResponse, Response, StreamingResponse

from tutti.config import Settings

# Unfinished files of all backends, below DATA_DIR
STAGING = ".staging"
# Read cache of the S3 backend, below DATA_DIR
S3_CACHE = ".s3-cache"
# Files in the S3 read cache unused for this long are removed by purge_read_cache
S3_CACHE_MAX_AGE_SECONDS = 2 * 24 * 3600
# Caches of the instance per group, below DATA_DIR/<group_id>/ (Meine Mappe, parts with metadata)
INSTANCE_CACHE = "cache"
# Files there unused for this long are removed by purge_local_files, as the modules do at a build
INSTANCE_CACHE_MAX_AGE_SECONDS = 3 * 24 * 3600
CHUNK_BYTES = 1024 * 1024


class FileStore(Protocol):
    """Storage of finished files by key."""

    def save(self, key: str, source: Path) -> None:
        """Stores a finished local file under the key; the source is moved or removed.

        :param key: Target key.
        :param source: Local file, below ``staging_directory`` or ``DATA_DIR``.
        """

    def write_bytes(self, key: str, content: bytes) -> None:
        """Stores a small file from memory.

        :param key: Target key.
        :param content: Content of the file.
        """

    def local_path(self, key: str) -> AbstractContextManager[Path]:
        """Gives a local file with the content of the key while the context lasts.

        :param key: The key.
        :return: Context manager yielding the path; do not change or keep the file.
        :raises FileNotFoundError: When the key does not exist.
        """

    def size(self, key: str) -> int | None:
        """Tells the size of a stored file.

        :param key: The key.
        :return: Size in bytes, ``None`` when the key does not exist.
        """

    def delete(self, key: str) -> None:
        """Removes a file, a missing key is fine.

        :param key: The key.
        """

    def delete_prefix(self, prefix: str) -> None:
        """Removes every file below a directory-like prefix.

        :param prefix: Prefix without trailing slash, for example ``<group_id>``.
        """

    def response(
        self,
        request: Request,
        key: str,
        media_type: str,
        headers: dict[str, str],
        filename: str | None = None,
        disposition: str = "attachment",
    ) -> Response:
        """Sends a stored file, answering ``Range`` requests with ``206``.

        :param request: The request, its ``Range`` header is honoured.
        :param key: The key.
        :param media_type: Media type of the file.
        :param headers: Extra headers such as ``Cache-Control``.
        :param filename: Name for ``Content-Disposition``, ``None`` sends none.
        :param disposition: ``attachment`` or ``inline``.
        :return: The response.
        :raises FileNotFoundError: When the key does not exist.
        """


def staging_directory(settings: Settings) -> Path:
    """Returns the local directory for files that are not finished yet.

    It lies below ``DATA_DIR``, so the local backend can store a finished file with a rename.

    :param settings: Settings with the data directory.
    :return: The directory, created when missing.
    """
    directory = settings.data_dir / STAGING
    directory.mkdir(parents=True, exist_ok=True)
    return directory


def staging_path(settings: Settings, suffix: str = "") -> Path:
    """Returns a fresh path in the staging directory.

    :param settings: Settings with the data directory.
    :param suffix: File suffix such as ``.pdf``.
    :return: Path of a file that does not exist yet.
    """
    return staging_directory(settings) / f"{uuid.uuid4()}{suffix}"


def check_key(key: str) -> str:
    """Refuses keys that could leave the storage root.

    Keys are built from ids and generated names, never from user input; this is a second line.

    :param key: The key.
    :return: The key unchanged.
    :raises ValueError: For absolute keys, empty parts or ``..``.
    """
    parts = key.split("/")
    if not key or key.startswith("/") or any(part in ("", ".", "..") for part in parts):
        raise ValueError(f"invalid storage key: {key!r}")
    return key


def content_disposition(disposition: str, filename: str) -> str:
    """Builds a ``Content-Disposition`` value like Starlette's ``FileResponse``.

    :param disposition: ``attachment`` or ``inline``.
    :param filename: Name of the download, may contain non-ASCII characters.
    :return: The header value.
    """
    quoted = quote(filename)
    if quoted != filename:
        return f"{disposition}; filename*=utf-8''{quoted}"
    return f'{disposition}; filename="{filename}"'


def parse_range(header: str | None, size: int) -> tuple[int, int] | None | bool:
    """Reads a single byte range of a ``Range`` header.

    :param header: Value of the header or ``None``.
    :param size: Size of the file.
    :return: ``(start, end)`` inclusive, ``None`` to send the whole file (no header, several
        ranges or another unit), ``False`` when the range cannot be satisfied.
    """
    if not header or not header.startswith("bytes=") or "," in header:
        return None
    first, _, last = header.removeprefix("bytes=").strip().partition("-")
    try:
        if first == "":
            suffix = int(last)
            if suffix <= 0:
                return False
            return max(size - suffix, 0), size - 1
        start = int(first)
        end = int(last) if last else size - 1
    except ValueError:
        return None
    if start >= size or end < start:
        return False
    return start, min(end, size - 1)


class LocalFileStore:
    """Files below ``DATA_DIR`` on the local disk, the default for self-hosting.

    :param root: The data directory.
    """

    def __init__(self, root: Path) -> None:
        """Keeps the root directory.

        :param root: The data directory.
        """
        self.root = root

    def path(self, key: str) -> Path:
        """Returns the path of a key.

        :param key: The key.
        :return: Path below the root.
        """
        return self.root / check_key(key)

    def save(self, key: str, source: Path) -> None:
        """Moves a finished file to its key, atomically on the same file system.

        :param key: Target key.
        :param source: The finished file.
        """
        target = self.path(key)
        target.parent.mkdir(parents=True, exist_ok=True)
        try:
            os.replace(source, target)
        except OSError as error:
            if error.errno != errno.EXDEV:
                raise
            # Staging on another file system: copy next to the target, then rename
            partial = target.with_name(f".{uuid.uuid4()}.part")
            try:
                shutil.copyfile(source, partial)
                os.replace(partial, target)
            finally:
                partial.unlink(missing_ok=True)
            source.unlink(missing_ok=True)

    def write_bytes(self, key: str, content: bytes) -> None:
        """Writes a small file under a temporary name and renames it.

        :param key: Target key.
        :param content: Content of the file.
        """
        target = self.path(key)
        target.parent.mkdir(parents=True, exist_ok=True)
        temporary = target.with_name(f".{uuid.uuid4()}.tmp")
        temporary.write_bytes(content)
        temporary.replace(target)

    @contextmanager
    def local_path(self, key: str) -> Iterator[Path]:
        """Yields the file itself.

        :param key: The key.
        :return: Context manager yielding the path.
        :raises FileNotFoundError: When the file is missing.
        """
        path = self.path(key)
        if not path.is_file():
            raise FileNotFoundError(key)
        yield path

    def size(self, key: str) -> int | None:
        """Tells the size of a file.

        :param key: The key.
        :return: Size in bytes or ``None``.
        """
        path = self.path(key)
        return path.stat().st_size if path.is_file() else None

    def delete(self, key: str) -> None:
        """Removes a file.

        :param key: The key.
        """
        self.path(key).unlink(missing_ok=True)

    def delete_prefix(self, prefix: str) -> None:
        """Removes a directory with everything in it.

        :param prefix: The directory key.
        """
        shutil.rmtree(self.path(prefix), ignore_errors=True)

    def response(
        self,
        request: Request,
        key: str,
        media_type: str,
        headers: dict[str, str],
        filename: str | None = None,
        disposition: str = "attachment",
    ) -> Response:
        """Sends the file with Starlette, which handles ``Range`` itself.

        :param request: The request.
        :param key: The key.
        :param media_type: Media type.
        :param headers: Extra headers.
        :param filename: Download name or ``None``.
        :param disposition: ``attachment`` or ``inline``.
        :return: The response.
        :raises FileNotFoundError: When the file is missing.
        """
        path = self.path(key)
        if not path.is_file():
            raise FileNotFoundError(key)
        return FileResponse(
            path,
            media_type=media_type,
            filename=filename,
            content_disposition_type=disposition,
            headers=headers,
        )


class S3FileStore:
    """Files in a bucket of an S3-compatible object store, shared by all instances.

    :param client: A boto3 S3 client.
    :param bucket: Name of the bucket.
    :param prefix: Key prefix inside the bucket, empty or ending without slash.
    :param data_dir: Local data directory for the read cache.
    """

    def __init__(self, client: object, bucket: str, prefix: str, data_dir: Path) -> None:
        """Keeps the connection details.

        :param client: A boto3 S3 client.
        :param bucket: Name of the bucket.
        :param prefix: Key prefix inside the bucket.
        :param data_dir: Local data directory for the read cache.
        """
        self.client = client
        self.bucket = bucket
        self.prefix = prefix.strip("/")
        self.cache = data_dir / S3_CACHE

    def object_key(self, key: str) -> str:
        """Puts the configured prefix in front of a key.

        :param key: The key.
        :return: Key of the object in the bucket.
        """
        check_key(key)
        return f"{self.prefix}/{key}" if self.prefix else key

    def head(self, key: str) -> dict | None:
        """Reads the metadata of an object.

        :param key: The key.
        :return: The answer of ``HeadObject``, ``None`` when the object does not exist.
        :raises botocore.exceptions.ClientError: For errors other than a missing object.
        """
        from botocore.exceptions import ClientError

        try:
            return self.client.head_object(Bucket=self.bucket, Key=self.object_key(key))
        except ClientError as error:
            if error.response.get("Error", {}).get("Code") in ("404", "NoSuchKey", "NotFound"):
                return None
            raise

    def save(self, key: str, source: Path) -> None:
        """Uploads a finished file and removes the local copy.

        :param key: Target key.
        :param source: The finished file.
        """
        try:
            self.client.upload_file(str(source), self.bucket, self.object_key(key))
        finally:
            source.unlink(missing_ok=True)

    def write_bytes(self, key: str, content: bytes) -> None:
        """Uploads a small file from memory.

        :param key: Target key.
        :param content: Content of the file.
        """
        self.client.put_object(Bucket=self.bucket, Key=self.object_key(key), Body=content)

    @contextmanager
    def local_path(self, key: str) -> Iterator[Path]:
        """Yields a cached local copy, downloading it when the cache lacks this version.

        The cache file is named after key and ETag, so a replaced object gets a new file.

        :param key: The key.
        :return: Context manager yielding the path.
        :raises FileNotFoundError: When the object does not exist.
        """
        head = self.head(key)
        if head is None:
            raise FileNotFoundError(key)
        version = hashlib.sha256(f"{key}\0{head.get('ETag', '')}".encode()).hexdigest()
        path = self.cache / version[:2] / f"{version}{Path(key).suffix}"
        if path.is_file():
            # The mtime marks the last use for purge_read_cache
            with suppress(OSError):
                os.utime(path)
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            partial = path.with_name(f".{uuid.uuid4()}.part")
            try:
                self.client.download_file(self.bucket, self.object_key(key), str(partial))
                partial.replace(path)
            finally:
                partial.unlink(missing_ok=True)
        yield path

    def size(self, key: str) -> int | None:
        """Tells the size of an object.

        :param key: The key.
        :return: Size in bytes or ``None``.
        """
        head = self.head(key)
        return None if head is None else int(head["ContentLength"])

    def delete(self, key: str) -> None:
        """Removes an object; S3 accepts deleting a missing key.

        :param key: The key.
        """
        self.client.delete_object(Bucket=self.bucket, Key=self.object_key(key))

    def delete_prefix(self, prefix: str) -> None:
        """Removes all objects below a prefix, a thousand per request.

        :param prefix: The directory key.
        """
        paginator = self.client.get_paginator("list_objects_v2")
        for page in paginator.paginate(Bucket=self.bucket, Prefix=self.object_key(prefix) + "/"):
            objects = [{"Key": item["Key"]} for item in page.get("Contents", [])]
            if objects:
                self.client.delete_objects(
                    Bucket=self.bucket, Delete={"Objects": objects, "Quiet": True}
                )

    def response(
        self,
        request: Request,
        key: str,
        media_type: str,
        headers: dict[str, str],
        filename: str | None = None,
        disposition: str = "attachment",
    ) -> Response:
        """Streams the object through the app, so access stays behind the checked route.

        :param request: The request.
        :param key: The key.
        :param media_type: Media type.
        :param headers: Extra headers.
        :param filename: Download name or ``None``.
        :param disposition: ``attachment`` or ``inline``.
        :return: ``200`` with the whole file, ``206`` with a range or ``416``.
        :raises FileNotFoundError: When the object does not exist.
        """
        head = self.head(key)
        if head is None:
            raise FileNotFoundError(key)
        size = int(head["ContentLength"])
        headers = {**headers, "Accept-Ranges": "bytes"}
        if filename is not None:
            headers["Content-Disposition"] = content_disposition(disposition, filename)
        wanted = parse_range(request.headers.get("range"), size)
        if wanted is False:
            return Response(
                status_code=status.HTTP_416_RANGE_NOT_SATISFIABLE,
                headers={**headers, "Content-Range": f"bytes */{size}"},
            )
        arguments = {"Bucket": self.bucket, "Key": self.object_key(key)}
        status_code = status.HTTP_200_OK
        length = size
        if wanted is not None:
            start, end = wanted
            arguments["Range"] = f"bytes={start}-{end}"
            headers["Content-Range"] = f"bytes {start}-{end}/{size}"
            status_code = status.HTTP_206_PARTIAL_CONTENT
            length = end - start + 1
        headers["Content-Length"] = str(length)
        if request.method == "HEAD":
            return Response(status_code=status_code, headers=headers, media_type=media_type)
        from botocore.exceptions import ClientError

        try:
            body = self.client.get_object(**arguments)["Body"]
        except ClientError as error:
            # Deleted between the size check and the download
            if error.response.get("Error", {}).get("Code") in ("404", "NoSuchKey", "NotFound"):
                raise FileNotFoundError(key) from error
            raise

        def chunks() -> Iterator[bytes]:
            """Passes the object on in pieces and closes the connection at the end.

            :return: Iterator over the content.
            """
            try:
                yield from body.iter_chunks(CHUNK_BYTES)
            finally:
                body.close()

        return StreamingResponse(
            chunks(), status_code=status_code, media_type=media_type, headers=headers
        )


def purge_local_files(settings: Settings, max_age_seconds: int = S3_CACHE_MAX_AGE_SECONDS) -> int:
    """Removes old files of the S3 read cache, of the caches per group and leftover staging files.

    Runs with the nightly reconciliation of the quotas. A staging file older than the limit
    belongs to no running request any more. The caches per group expire at the next build in
    their group as well; this also clears groups where nothing is built any more and copies of
    deleted groups, which ``delete_prefix`` of the S3 backend does not reach. Cache folders left
    empty go as well, so a deleted group leaves nothing in them behind.

    :param settings: Settings with the data directory.
    :param max_age_seconds: Age of the last change or use after which a file goes.
    :return: Number of files removed.
    """
    cutoff = time.time() - max_age_seconds
    removed = 0
    for directory in (settings.data_dir / S3_CACHE, settings.data_dir / STAGING):
        if not directory.is_dir():
            continue
        for path in directory.rglob("*"):
            with suppress(OSError):
                if path.is_file() and path.stat().st_mtime < cutoff:
                    path.unlink()
                    removed += 1
    cache_cutoff = time.time() - INSTANCE_CACHE_MAX_AGE_SECONDS
    for path in settings.data_dir.glob(f"*/{INSTANCE_CACHE}/*/*"):
        with suppress(OSError):
            if path.is_file() and path.stat().st_mtime < cache_cutoff:
                path.unlink()
                removed += 1
            # Hidden work directory of a forScore export whose process died (#408)
            elif (
                path.is_dir() and path.name.startswith(".") and path.stat().st_mtime < cache_cutoff
            ):
                shutil.rmtree(path)
                removed += 1
    # Empty cache folders stay behind otherwise, above all those of deleted groups (#360); the
    # next build creates them again
    for directory in [
        *settings.data_dir.glob(f"*/{INSTANCE_CACHE}/*"),
        *settings.data_dir.glob(f"*/{INSTANCE_CACHE}"),
    ]:
        with suppress(OSError):
            if directory.is_dir() and not any(directory.iterdir()):
                directory.rmdir()
    return removed


def s3_client(settings: Settings) -> object:
    """Creates the boto3 client from the ``S3_*`` settings.

    Empty settings fall back to the usual sources of boto3 (``AWS_*`` variables, instance roles).

    :param settings: Settings of the app.
    :return: The client.
    """
    import boto3
    from botocore.config import Config

    options: dict[str, object] = {
        "config": Config(
            # Path-style works with MinIO, Garage and most self-hosted stores
            s3={"addressing_style": "path" if settings.s3_path_style else "auto"},
            retries={"max_attempts": 3, "mode": "standard"},
        )
    }
    if settings.s3_endpoint_url:
        options["endpoint_url"] = settings.s3_endpoint_url
    if settings.s3_region:
        options["region_name"] = settings.s3_region
    if settings.s3_access_key_id:
        options["aws_access_key_id"] = settings.s3_access_key_id
        options["aws_secret_access_key"] = settings.s3_secret_access_key.get_secret_value()
    return boto3.client("s3", **options)


_stores: dict[tuple, FileStore] = {}


def file_store(settings: Settings) -> FileStore:
    """Returns the file store the settings describe, one per configuration.

    :param settings: Settings of the app.
    :return: The store.
    :raises ValueError: When ``STORAGE_BACKEND=s3`` lacks ``S3_BUCKET``.
    """
    identity = (
        settings.storage_backend,
        str(settings.data_dir),
        settings.s3_bucket,
        settings.s3_prefix,
        settings.s3_endpoint_url,
    )
    store = _stores.get(identity)
    if store is None:
        if settings.storage_backend == "s3":
            if not settings.s3_bucket:
                raise ValueError("STORAGE_BACKEND=s3 braucht S3_BUCKET.")
            store = S3FileStore(
                s3_client(settings), settings.s3_bucket, settings.s3_prefix, settings.data_dir
            )
        else:
            store = LocalFileStore(settings.data_dir)
        _stores[identity] = store
    return store


def forget_stores() -> None:
    """Drops the cached stores, for tests that change the storage settings."""
    _stores.clear()
