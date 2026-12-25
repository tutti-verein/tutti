# SPDX-License-Identifier: AGPL-3.0-or-later
"""ASGI middleware that adds the Content Security Policy and related headers."""

from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send


def build_security_headers(idp_origin: str) -> dict[str, str]:
    """Builds the default headers of every response.

    ``form-action`` also names the IdP, because the logout form redirects to its end session
    endpoint and browsers check every redirect of a form submission against this directive.

    Only Tutti itself may frame a page (``frame-ancestors``): the pages of a receipt show their PDF
    in a frame, any other site could lay an invisible page of Tutti under its own buttons (#1046).

    :param idp_origin: Origin of the identity provider.
    :return: Header names mapped to their values.
    """
    return {
        "Content-Security-Policy": "default-src 'self'; img-src 'self' data:; object-src 'none'; "
        f"base-uri 'self'; frame-ancestors 'self'; form-action 'self' {idp_origin}",
        "Referrer-Policy": "same-origin",
        "X-Content-Type-Options": "nosniff",
    }


class SecurityHeadersMiddleware:
    """Adds default headers; a route can override one by setting it itself."""

    def __init__(self, app: ASGIApp, *, idp_origin: str) -> None:
        """Wraps the given ASGI app.

        :param app: Next ASGI app in the chain.
        :param idp_origin: Origin of the identity provider, allowed as form target.
        """
        self.app = app
        self.headers = build_security_headers(idp_origin)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Passes the request on and adds missing security headers to HTTP responses.

        :param scope: ASGI connection scope.
        :param receive: ASGI receive channel.
        :param send: ASGI send channel.
        """
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def send_with_headers(message: Message) -> None:
            """Adds the default headers to the response start, keeping those a route already set.

            :param message: ASGI message on its way to the client.
            """
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                for name, value in self.headers.items():
                    headers.setdefault(name, value)
            await send(message)

        await self.app(scope, receive, send_with_headers)
