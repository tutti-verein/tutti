# SPDX-License-Identifier: AGPL-3.0-or-later
"""ASGI middleware that caps the size of request bodies."""

from fastapi import HTTPException, status
from starlette.datastructures import Headers
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from tutti.i18n import N_, _

MULTIPART_OVERHEAD_BYTES = 64 * 1024
TOO_LARGE = N_("Die Datei ist zu groß.")


class BodySizeLimitMiddleware:
    """Stops a request while it is being received, before it can fill the disk.

    The check sits in `receive`, so the error surfaces where the route reads its body and
    reaches the normal error page. Requests without Content-Length are counted as well.
    """

    def __init__(self, app: ASGIApp, max_upload_bytes: int) -> None:
        """Wraps the given ASGI app with a body size limit.

        :param app: Next ASGI app in the chain.
        :param max_upload_bytes: Largest allowed file size, multipart overhead comes on top.
        """
        self.app = app
        self.max_body_bytes = max_upload_bytes + MULTIPART_OVERHEAD_BYTES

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

        async def limited_receive() -> Message:
            """Receives the next body chunk and stops once the limit is exceeded.

            :return: ASGI message from the client.
            :raises HTTPException: 413 when Content-Length or the received bytes exceed the limit.
            """
            nonlocal received_bytes
            if declared_length.isdigit() and int(declared_length) > self.max_body_bytes:
                raise HTTPException(status.HTTP_413_CONTENT_TOO_LARGE, _(TOO_LARGE))

            message = await receive()
            if message["type"] == "http.request":
                received_bytes += len(message.get("body", b""))
                if received_bytes > self.max_body_bytes:
                    raise HTTPException(status.HTTP_413_CONTENT_TOO_LARGE, _(TOO_LARGE))
            return message

        await self.app(scope, limited_receive, send)
