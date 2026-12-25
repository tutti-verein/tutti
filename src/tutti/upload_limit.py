# SPDX-License-Identifier: AGPL-3.0-or-later
"""ASGI middleware that caps the size of request bodies."""

from collections.abc import Awaitable, Callable

from fastapi import HTTPException, status
from starlette.datastructures import Headers
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from tutti.i18n import N_, _

MULTIPART_OVERHEAD_BYTES = 64 * 1024
# Most files of one form, the limit of the framework (``Request.form``)
MAX_FORM_FILES = 1000
TOO_LARGE = N_("Die Datei ist zu groß.")


class BodySizeLimitMiddleware:
    """Stops a request while it is being received, before it can fill the disk.

    The check sits in `receive`, so the error surfaces where the route reads its body and
    reaches the normal error page. Requests without Content-Length are counted as well.
    """

    def __init__(
        self,
        app: ASGIApp,
        max_upload_bytes: int,
        larger_limit: Callable[[Scope], Awaitable[int | None]] | None = None,
    ) -> None:
        """Wraps the given ASGI app with a body size limit.

        :param app: Next ASGI app in the chain.
        :param max_upload_bytes: Largest allowed file size, multipart overhead comes on top.
        :param larger_limit: Asked once per request when its body exceeds that size; gives the
            file size this request may have, ``None`` for no exception.
        """
        self.app = app
        self.max_body_bytes = max_upload_bytes + MULTIPART_OVERHEAD_BYTES
        self.larger_limit = larger_limit

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Passes the request on with a receive channel that counts the body bytes.

        :param scope: ASGI connection scope.
        :param receive: ASGI receive channel.
        :param send: ASGI send channel.
        """
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        declared_length = Headers(scope=scope).get("content-length", "0")
        received_bytes = 0
        limit = self.max_body_bytes
        asked = self.larger_limit is None

        async def check(size: int) -> None:
            """Refuses a body that is too large for this request.

            :param size: Declared or received bytes.
            :raises HTTPException: 413 when the size exceeds the limit.
            """
            nonlocal limit, asked
            if size > limit and not asked:
                asked = True
                larger = await self.larger_limit(scope)
                if larger is not None:
                    limit = larger + MULTIPART_OVERHEAD_BYTES
            if size > limit:
                raise HTTPException(status.HTTP_413_CONTENT_TOO_LARGE, _(TOO_LARGE))

        async def limited_receive() -> Message:
            """Receives the next body chunk and stops once the limit is exceeded.

            :return: ASGI message from the client.
            :raises HTTPException: 413 when Content-Length or the received bytes exceed the limit.
            """
            nonlocal received_bytes
            if declared_length.isdigit():
                await check(int(declared_length))

            message = await receive()
            if message["type"] == "http.request":
                received_bytes += len(message.get("body", b""))
                await check(received_bytes)
            return message

        await self.app(scope, limited_receive, send)
