# SPDX-License-Identifier: AGPL-3.0-or-later
"""Requests the app may safely send again: the header ``Idempotency-Key`` (#1061).

An answer can get lost on the way, the app then cannot know whether its request was carried out. A
writing request with an ``Idempotency-Key`` is carried out once: whoever sends it again gets the
stored answer of the first time.

How it fits together:

* ``tutti.access`` calls ``claim`` for every authenticated API request with the header. It writes
  the key as the first statement of the transaction of the request, so key and change are saved
  together or not at all. A second request with the same key waits at this statement.
* ``IdempotencyMiddleware`` holds the answer back until ``Claim.finish`` stored it. A refused
  request (4xx) gives its key back, it changed nothing.
* A repeated request ends in ``RepeatedRequestError``, ``send_stored_answer`` turns it into the
  first answer.

Answers are encrypted with a key derived from ``SECRET_KEY``: some hold bank data or a link that is
shown only once and stored only as a hash. They are deleted after ``KEEP``.
The rights of the user are not checked again except for access to the group: the answer went to
this user before.
"""

import base64
import contextlib
import hashlib
import hmac
import json
import logging
import uuid
from dataclasses import dataclass
from datetime import timedelta

from cryptography.fernet import Fernet, InvalidToken, MultiFernet
from fastapi import HTTPException, Request, Response, status
from fastapi.concurrency import run_in_threadpool
from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import OperationalError, SQLAlchemyError
from sqlalchemy.orm import Session
from starlette.datastructures import Headers, UploadFile
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from tutti.api.errors import ApiError
from tutti.config import Settings
from tutti.i18n import N_, _
from tutti.models import IdempotencyKey, User
from tutti.models.base import utc_now

logger = logging.getLogger(__name__)

HEADER = "Idempotency-Key"
# Tells the client that it got the answer of an earlier request
REPLAYED_HEADER = "Idempotency-Replayed"
API_PREFIX = "/api/v1/"
SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
MAX_KEY_LENGTH = 128
# How long a request can be sent again: a phone may stay without network over a weekend trip
KEEP = timedelta(days=7)
# A larger answer is not stored; no writing route comes near it
MAX_ANSWER_BYTES = 1024 * 1024
# A repeated request waits this long for the first one, then it is told to come back
WAIT_FOR_FIRST = "5s"
RETRY_AFTER_SECONDS = 5
# Without an answer after this time the server stopped between saving and answering
STILL_RUNNING = timedelta(minutes=15)
# Expired rows removed after each request with a key; the nightly run takes the rest
PURGE_BATCH = 100
# SQLSTATE of a statement that gave up waiting for a lock
LOCK_NOT_AVAILABLE = "55P03"
# Name of the claim in the state of the request, shared by the dependency and the middleware
STATE = "idempotency_claim"

INVALID_KEY = N_("Der Idempotency-Key muss aus 1 bis 128 druckbaren ASCII-Zeichen bestehen.")
REUSED_KEY = N_("Dieser Idempotency-Key gehört schon zu einer anderen Anfrage.")
IN_PROGRESS = N_("Diese Anfrage wird gerade bearbeitet. Bitte versuche es gleich noch einmal.")
ALREADY_DONE = N_(
    "Diese Anfrage ist schon angekommen, ihre Antwort liegt nicht mehr vor. Bitte lade den Stand "
    "neu."
)


class RepeatedRequestError(Exception):
    """Ends a request that was carried out before, with the answer of the first time.

    :param status_code: Status of the first answer.
    :param body: JSON of the first answer, empty for one without content.
    """

    def __init__(self, status_code: int, body: bytes) -> None:
        super().__init__("request was carried out before")
        self.status_code = status_code
        self.body = body


@dataclass(frozen=True)
class Claim:
    """A request that holds its key and has not been answered yet.

    :ivar db: Session of the request.
    :ivar settings: Settings of the app, they hold the secret.
    :ivar id: Id of the row this request wrote.
    :ivar user_id: The user of the request.
    :ivar key_hash: Hash of the key.
    :ivar fingerprint: What the request asked for.
    """

    db: Session
    settings: Settings
    id: uuid.UUID
    user_id: uuid.UUID
    key_hash: str
    fingerprint: str

    def finish(self, status_code: int, body: bytes | None) -> None:
        """Stores the answer, or gives the key back when the request was refused.

        A failure is only logged: the change is saved and the client shall get its answer. Sent
        again, the request then ends in 409 instead of being carried out twice.

        :param status_code: Status of the answer.
        :param body: JSON of the answer, ``None`` when it cannot be stored.
        """
        if status_code >= status.HTTP_500_INTERNAL_SERVER_ERROR:
            # Unknown how far it came. Without a commit the row is gone with the transaction
            return
        try:
            # Whatever the route did not commit is lost when its session closes, not saved here
            self.db.rollback()
            if status_code >= status.HTTP_300_MULTIPLE_CHOICES:
                self.db.execute(delete(IdempotencyKey).where(IdempotencyKey.id == self.id))
            else:
                self._store(status_code, body)
            self.db.commit()
            purge_expired_keys(self.db)
            self.db.commit()
        except SQLAlchemyError:
            logger.exception("The answer to a request with an Idempotency-Key was not stored")
            self.db.rollback()

    def _store(self, status_code: int, body: bytes | None) -> None:
        """Writes the answer into the row, which is missing when the route committed nothing.

        :param status_code: Status of the answer.
        :param body: JSON of the answer or ``None``.
        """
        answer = {
            "status_code": status_code,
            "answer_token": None if body is None else _cipher(self.settings).encrypt(body).decode(),
        }
        self.db.execute(
            insert(IdempotencyKey)
            .values(
                id=self.id,
                user_id=self.user_id,
                key_hash=self.key_hash,
                fingerprint=self.fingerprint,
                created_at=utc_now(),
                **answer,
            )
            .on_conflict_do_update(index_elements=["user_id", "key_hash"], set_=answer)
        )


def _cipher(settings: Settings) -> MultiFernet:
    """Derives the key for stored answers from ``SECRET_KEY``, so it is never the session key.

    During a rotation ``SECRET_KEY_PREVIOUS`` still reads the older answers. Without it they count
    as lost.

    :param settings: Settings with the secrets.
    :return: The cipher.
    """
    ciphers = []
    for secret in (settings.secret_key, settings.secret_key_previous):
        value = secret.get_secret_value().encode()
        if value:
            derived = hmac.new(value, b"tutti-idempotency-answer", hashlib.sha256).digest()
            ciphers.append(Fernet(base64.urlsafe_b64encode(derived)))
    return MultiFernet(ciphers)


def requested_key(request: Request) -> str | None:
    """Reads the key of a writing API request.

    :param request: Current request.
    :return: The key, ``None`` without the header and for reading requests.
    :raises HTTPException: 422 for an empty or overlong key or one with other characters.
    """
    if request.method in SAFE_METHODS:
        return None
    key = request.headers.get(HEADER)
    if key is None:
        return None
    if not 0 < len(key) <= MAX_KEY_LENGTH or not key.isascii() or not key.isprintable():
        raise _refusal(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "idempotency_key_invalid", INVALID_KEY
        )
    return key


def holds_key(request: Request) -> bool:
    """Tells whether the key of the request is written but not saved yet.

    Until the route commits its change nothing else may commit in this session.

    :param request: Current request.
    :return: ``True`` for a request that ``claim`` let through.
    """
    return getattr(request.state, STATE, None) is not None


async def content_digest(request: Request) -> str | None:
    """Hashes the content of a request that carries a key, for its fingerprint.

    JSON counts by its values, a client may order the fields differently the second time. Of an
    uploaded file name and size count, its bytes are not read again.

    :param request: Current request; FastAPI has read its body already.
    :return: SHA-256 in hex, ``None`` for a request without a key.
    :raises HTTPException: As ``requested_key``.
    """
    if requested_key(request) is None:
        return None
    content_type = request.headers.get("content-type", "")
    if content_type.startswith(("multipart/form-data", "application/x-www-form-urlencoded")):
        parts = [
            [name, "file", value.filename, value.size]
            if isinstance(value, UploadFile)
            else [name, "text", value]
            for name, value in (await request.form()).multi_items()
        ]
        return _digest(json.dumps(parts).encode())
    body = await request.body()
    with contextlib.suppress(ValueError):
        body = json.dumps(json.loads(body), sort_keys=True).encode()
    return _digest(body)


def _digest(data: bytes) -> str:
    """Hashes bytes.

    :param data: The bytes.
    :return: SHA-256 in hex.
    """
    return hashlib.sha256(data).hexdigest()


def claim(request: Request, db: Session, user: User, content: str) -> None:
    """Takes the key of the request, or ends the request when it was carried out before.

    Must be the first statement of the transaction: it may roll back.

    :param request: Current request with a key.
    :param db: Session of the request, without open changes.
    :param user: The authenticated user; keys of different users never meet.
    :param content: Result of ``content_digest``.
    :raises RepeatedRequestError: When the request was carried out and its answer is stored.
    :raises HTTPException: 422 when the key belongs to another request, 409 when the first one is
        still at work or its answer is not stored.
    """
    key = requested_key(request) or ""
    target = json.dumps([request.method, request.url.path, request.url.query, content])
    own = Claim(
        db=db,
        settings=request.app.state.settings,
        id=uuid.uuid4(),
        user_id=user.id,
        key_hash=_digest(key.encode()),
        fingerprint=_digest(target.encode()),
    )
    # Kept too long already: the request counts as new
    db.execute(
        delete(IdempotencyKey).where(
            IdempotencyKey.user_id == own.user_id,
            IdempotencyKey.key_hash == own.key_hash,
            IdempotencyKey.created_at < utc_now() - KEEP,
        ),
        execution_options={"synchronize_session": False},
    )
    if _insert(own):
        setattr(request.state, STATE, own)
        return
    first = db.scalar(
        select(IdempotencyKey).where(
            IdempotencyKey.user_id == own.user_id, IdempotencyKey.key_hash == own.key_hash
        )
    )
    if first is None:
        # Given back between the two statements: the first request was refused
        raise _in_progress()
    if first.fingerprint != own.fingerprint:
        raise _refusal(status.HTTP_422_UNPROCESSABLE_CONTENT, "idempotency_key_reused", REUSED_KEY)
    if first.status_code is None and utc_now() - first.created_at < STILL_RUNNING:
        raise _in_progress()
    if first.status_code is None or first.answer_token is None:
        raise _refusal(status.HTTP_409_CONFLICT, "request_already_done", ALREADY_DONE)
    try:
        body = _cipher(own.settings).decrypt(first.answer_token.encode())
    except InvalidToken:
        raise _refusal(status.HTTP_409_CONFLICT, "request_already_done", ALREADY_DONE) from None
    raise RepeatedRequestError(first.status_code, body)


def _insert(own: Claim) -> bool:
    """Writes the row of the request, waiting a moment for another request with the same key.

    :param own: The claim to write.
    :return: ``False`` when the key is taken.
    :raises HTTPException: 409 when the other request takes too long.
    """
    db = own.db
    before = db.scalar(select(func.current_setting("lock_timeout")))
    db.execute(select(func.set_config("lock_timeout", WAIT_FOR_FIRST, True)))
    try:
        written = db.scalar(
            insert(IdempotencyKey)
            .values(
                id=own.id,
                user_id=own.user_id,
                key_hash=own.key_hash,
                fingerprint=own.fingerprint,
                created_at=utc_now(),
            )
            .on_conflict_do_nothing(index_elements=["user_id", "key_hash"])
            .returning(IdempotencyKey.id)
        )
    except OperationalError as error:
        if getattr(error.orig, "sqlstate", None) != LOCK_NOT_AVAILABLE:
            raise
        db.rollback()
        raise _in_progress() from None
    db.execute(select(func.set_config("lock_timeout", before, True)))
    return written is not None


def _in_progress() -> HTTPException:
    """Builds the answer while the first request is still at work.

    :return: 409 with ``Retry-After``.
    """
    return _refusal(
        status.HTTP_409_CONFLICT,
        "request_in_progress",
        IN_PROGRESS,
        {"Retry-After": str(RETRY_AFTER_SECONDS)},
    )


def _refusal(
    status_code: int, code: str, message: str, headers: dict[str, str] | None = None
) -> HTTPException:
    """Builds a refusal with a code the app can act on.

    :param status_code: HTTP status.
    :param code: Key for the app.
    :param message: Message id of the text for the user.
    :param headers: Extra headers.
    :return: The exception to raise.
    """
    return ApiError(status_code, code, _(message), headers=headers)


def purge_expired_keys(db: Session, limit: int | None = PURGE_BATCH) -> None:
    """Deletes rows that are older than ``KEEP``: some after each request, all at night.

    Rows another request is deleting are left out, so two requests never wait for each other.

    :param db: Database session; the caller commits.
    :param limit: How many rows at most, ``None`` for all.
    """
    expired = (
        select(IdempotencyKey.id)
        .where(IdempotencyKey.created_at < utc_now() - KEEP)
        .limit(limit)
        .with_for_update(skip_locked=True)
    )
    db.execute(
        delete(IdempotencyKey).where(IdempotencyKey.id.in_(expired)),
        execution_options={"synchronize_session": False},
    )


async def send_stored_answer(_request: Request, error: Exception) -> Response:
    """Answers a repeated request with what the first one got.

    :param _request: The repeated request.
    :param error: The ``RepeatedRequestError``.
    :return: Status and JSON of the first answer, marked with ``Idempotency-Replayed``.
    """
    assert isinstance(error, RepeatedRequestError)
    return Response(
        error.body,
        status_code=error.status_code,
        media_type="application/json" if error.body else None,
        headers={REPLAYED_HEADER: "true"},
    )


class IdempotencyMiddleware:
    """Stores the answer of a request with a key before the client gets it."""

    def __init__(self, app: ASGIApp) -> None:
        """Wraps the given ASGI app.

        :param app: Next ASGI app in the chain.
        """
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Passes other requests through and collects the answer of one with a key.

        :param scope: ASGI connection scope.
        :param receive: ASGI receive channel.
        :param send: ASGI send channel.
        """
        if (
            scope["type"] != "http"
            or scope["method"] in SAFE_METHODS
            or not scope["path"].startswith(API_PREFIX)
            or HEADER not in Headers(scope=scope)
        ):
            await self.app(scope, receive, send)
            return
        # Made here, so the state the dependency writes to is the one read below
        state = scope.setdefault("state", {})
        held: list[Message] = []
        body = bytearray()
        released = False

        async def release(answer: bytes | None) -> None:
            """Stores the answer and sends everything held back.

            :param answer: Complete JSON of the answer, ``None`` when it is not stored.
            """
            nonlocal released
            released = True
            own: Claim | None = state.get(STATE)
            if own is not None:
                await run_in_threadpool(own.finish, held[0]["status"], answer)
            for message in held:
                await send(message)

        async def collecting_send(message: Message) -> None:
            """Holds the answer back until it is complete.

            :param message: ASGI message of the app.
            """
            if released:
                await send(message)
                return
            held.append(message)
            if message["type"] == "http.response.start":
                kind = Headers(raw=message["headers"]).get("content-type")
                if kind is not None and not kind.startswith("application/json"):
                    await release(None)
                return
            body.extend(message.get("body", b""))
            if len(body) > MAX_ANSWER_BYTES:
                await release(None)
            elif not message.get("more_body", False):
                await release(bytes(body))

        await self.app(scope, receive, collecting_send)
