# SPDX-License-Identifier: AGPL-3.0-or-later
"""What a member needs to connect an AI assistant to the MCP server (#456).

The profile page shows the address of the MCP server and the client id of the public OAuth client
"Tutti MCP" at the identity provider, both to copy, and links the guide on the project website
(``GUIDE_URL``) for the steps per assistant. ``GET /api/v1/server`` names the same values for the
native app. Nothing here is secret: the client is public (PKCE,
no secret), and the assistant only gets what its member may do, because the member logs in.

The operator names the assistants whose callback addresses are registered at the provider in
``MCP_ASSISTANTS`` (keys of ``ASSISTANTS``). The page names these with the icon of their maker;
every other MCP client works only if the provider accepts its callback. The section shows up as
soon as ``MCP_OIDC_CLIENT_ID`` is set: without a client id no assistant can log in at a provider
without dynamic registration (PocketID, Entra ID).

Behind an MCP gateway such as LiteLLM (``MCP_GATEWAY_URL``) members connect to the gateway, which
holds the OAuth client and the token of each member; the page then shows the gateway's address of
the server and no client id.

This module imports nothing of the settings at run time, so ``config.py`` can check the keys of
``MCP_ASSISTANTS`` against ``ASSISTANTS``.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from tutti.config import Settings

# Path of the MCP endpoint in the MCP container, the address is BASE_URL with it by default
MCP_PATH = "/mcp"
# Token endpoint below it, only with Entra (mcp_server/entra_relay.py)
TOKEN_PATH = "/token"
# Guide for members on the project website: steps for Claude, Claude Code and other MCP clients.
# The steps live there and not in the app, they change with the assistants, not with Tutti.
GUIDE_URL = "https://tutti-verein.app/docs/apps/ki-assistent/"


@dataclass(frozen=True)
class Assistant:
    """An AI assistant the profile page can name, with the icon of its maker.

    :param key: Value in ``MCP_ASSISTANTS``.
    :param label: Name on the page.
    :param icon: Bootstrap icon (``bi-<icon>``) of the maker, from the vendored icon font.
    """

    key: str
    label: str
    icon: str


# Assistants that can connect a remote MCP server with OAuth. Claude was verified with PocketID and
# Entra ID on 02.12.2026; the guide on the website has the steps for each.
ASSISTANTS: tuple[Assistant, ...] = (
    Assistant("claude", "Claude", "claude"),
    Assistant("chatgpt", "ChatGPT", "openai"),
    Assistant("gemini", "Gemini", "google"),
    Assistant("copilot", "Microsoft Copilot", "microsoft"),
    Assistant("mistral", "Le Chat (Mistral)", "stars"),
    Assistant("perplexity", "Perplexity", "perplexity"),
)
ASSISTANTS_BY_KEY: dict[str, Assistant] = {assistant.key: assistant for assistant in ASSISTANTS}


def public_url(settings: Settings) -> str:
    """Names the public address of the MCP endpoint, the resource of its tokens.

    :param settings: App settings.
    :return: ``MCP_PUBLIC_URL``, or ``BASE_URL`` with ``/mcp`` when it is empty.
    """
    return settings.mcp_public_url.strip() or settings.base_url.rstrip("/") + MCP_PATH


def gateway_url(settings: Settings) -> str:
    """Names the address of the MCP server in a gateway, empty when members connect directly.

    :param settings: App settings.
    :return: ``MCP_GATEWAY_URL`` without surrounding blanks.
    """
    return settings.mcp_gateway_url.strip()


def connect_url(settings: Settings) -> str:
    """Names the address a member enters in the assistant.

    Behind a gateway that is the gateway's address of the server; ``MCP_PUBLIC_URL`` is then the
    internal address the gateway calls, which members cannot reach.

    :param settings: App settings.
    :return: ``MCP_GATEWAY_URL``, otherwise the public address of the server.
    """
    return gateway_url(settings) or public_url(settings)


def mcp_enabled(settings: Settings) -> bool:
    """Tells whether members can connect an assistant.

    Directly they need the client id of the public client at the provider; behind a gateway the
    gateway holds the client and its address is enough.

    :param settings: App settings.
    :return: ``True`` when ``MCP_OIDC_CLIENT_ID`` or ``MCP_GATEWAY_URL`` is set.
    """
    return bool(settings.mcp_oidc_client_id.strip() or gateway_url(settings))


def member_client_id(settings: Settings) -> str:
    """Names the client id a member enters, none behind a gateway.

    :param settings: App settings.
    :return: ``MCP_OIDC_CLIENT_ID``, empty behind a gateway or when it is not set.
    """
    return "" if gateway_url(settings) else settings.mcp_oidc_client_id.strip()


def configured_assistants(settings: Settings) -> list[Assistant]:
    """Lists the assistants of ``MCP_ASSISTANTS`` in the order the operator wrote them.

    :param settings: App settings; ``config.py`` has already refused unknown keys.
    :return: The assistants, empty when the operator named none.
    """
    return [ASSISTANTS_BY_KEY[key] for key in settings.mcp_assistants]


def mcp_setup_context(settings: Settings) -> dict[str, object]:
    """Collects what the profile page shows about connecting an assistant.

    :param settings: App settings.
    :return: Template values ``mcp_enabled``, ``mcp_url``, ``mcp_client_id``, ``mcp_gateway``,
        ``mcp_assistants`` and ``mcp_guide_url``.
    """
    return {
        "mcp_enabled": mcp_enabled(settings),
        "mcp_url": connect_url(settings),
        "mcp_client_id": member_client_id(settings),
        "mcp_gateway": bool(gateway_url(settings)),
        "mcp_assistants": configured_assistants(settings),
        "mcp_guide_url": GUIDE_URL,
    }
