# SPDX-License-Identifier: AGPL-3.0-or-later
"""Signed cookie sessions that survive a change of ``SECRET_KEY``.

Behaves like Starlette's ``SessionMiddleware`` (same cookie format, flags and lifetime), but checks
a cookie against the current key and, when set, the previous one (``SECRET_KEY_PREVIOUS``). A
cookie signed with the previous key is valid and comes back signed with the current key in the
next response, with its original timestamp, so a rotation logs nobody out and does not extend a
session either. Sessions stay client-side; there is no server-side store to revoke them.
"""

import json
from base64 import b64decode, b64encode
from typing import Literal

from itsdangerous import BadSignature, TimestampSigner
from starlette.datastructures import MutableHeaders
from starlette.middleware.sessions import Session
from starlette.requests import HTTPConnection
from starlette.types import ASGIApp, Message, Receive, Scope, Send


class _FixedTimeSigner(TimestampSigner):
    """Timestamp signer that writes a given timestamp instead of the current time."""

    def __init__(self, secret_key: str, timestamp: int) -> None:
        """Remembers the timestamp to sign with.

        :param secret_key: Key to sign with.
        :param timestamp: Seconds since the epoch the signature carries.
        """
        super().__init__(secret_key)
        self._timestamp = timestamp

    def get_timestamp(self) -> int:
        """Returns the fixed timestamp.

        :return: The timestamp given to the constructor.
        """
        return self._timestamp


class RotatingSessionMiddleware:
    """Session middleware that signs with one key and accepts the current and a previous one."""

    def __init__(
        self,
        app: ASGIApp,
        secret_key: str,
        previous_secret_key: str = "",
        session_cookie: str = "session",
        max_age: int = 14 * 24 * 60 * 60,
        same_site: Literal["lax", "strict", "none"] = "lax",
        https_only: bool = False,
    ) -> None:
        """Prepares the signers and the cookie flags.

        :param app: Inner ASGI app.
        :param secret_key: Key that signs new and re-signed sessions.
        :param previous_secret_key: Former key still accepted for reading; empty means none.
        :param session_cookie: Name of the cookie.
        :param max_age: Lifetime of the cookie and of a signature in seconds.
        :param same_site: ``SameSite`` attribute of the cookie.
        :param https_only: Marks the cookie ``Secure``.
        """
        self.app = app
        self.secret_key = secret_key
        self.signer = TimestampSigner(secret_key)
        self.previous_signer = (
            TimestampSigner(previous_secret_key)
            if previous_secret_key and previous_secret_key != secret_key
            else None
        )
        self.session_cookie = session_cookie
        self.max_age = max_age
        self.security_flags = "httponly; samesite=" + same_site
        if https_only:
            self.security_flags += "; secure"

    def _read(self, raw: bytes) -> tuple[dict | None, int | None]:
        """Checks a cookie value against the current key, then the previous one.

        :param raw: Cookie value as sent by the browser.
        :return: The session data, or ``None`` when no key fits, and the original timestamp
            when the cookie needs re-signing (only for the previous key), else ``None``.
        """
        try:
            data = self.signer.unsign(raw, max_age=self.max_age)
            return json.loads(b64decode(data)), None
        except BadSignature:
            pass
        if self.previous_signer is None:
            return None, None
        try:
            data, signed_at = self.previous_signer.unsign(
                raw, max_age=self.max_age, return_timestamp=True
            )
        except BadSignature:
            return None, None
        return json.loads(b64decode(data)), int(signed_at.timestamp())

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Loads the session into the scope and writes it back with the response.

        :param scope: ASGI scope of the request.
        :param receive: ASGI receive channel.
        :param send: ASGI send channel.
        """
        if scope["type"] not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return

        connection = HTTPConnection(scope)
        initial_session_was_empty = True
        resign_at: int | None = None
        scope["session"] = Session()
        if self.session_cookie in connection.cookies:
            content, resign_at = self._read(connection.cookies[self.session_cookie].encode())
            if content is not None:
                scope["session"] = Session(content)
                initial_session_was_empty = False

        async def send_wrapper(message: Message) -> None:
            """Adds the Set-Cookie header when the session changed or needs a new signature.

            :param message: ASGI message on its way to the client.
            """
            if message["type"] == "http.response.start":
                session: Session = scope["session"]
                message.setdefault("headers", [])
                headers = MutableHeaders(scope=message)
                if session.accessed:
                    headers.add_vary_header("Cookie")
                if session and (session.modified or resign_at is not None):
                    payload = b64encode(json.dumps(session).encode())
                    # A changed session gets a fresh timestamp, a merely re-signed one keeps its own
                    signer = (
                        self.signer
                        if session.modified
                        else _FixedTimeSigner(self.secret_key, resign_at or 0)
                    )
                    headers.append(
                        "Set-Cookie",
                        f"{self.session_cookie}={signer.sign(payload).decode()}; path=/; "
                        f"Max-Age={self.max_age}; {self.security_flags}",
                    )
                elif session.modified and not initial_session_was_empty:
                    headers.append(
                        "Set-Cookie",
                        f"{self.session_cookie}=null; path=/; "
                        f"expires=Thu, 01 Jan 1970 00:00:00 GMT; {self.security_flags}",
                    )
            await send(message)

        await self.app(scope, receive, send_wrapper)
