# SPDX-License-Identifier: AGPL-3.0-or-later
"""Setting up the native app with a QR code: the profile page shows it, ``/app`` explains it.

The code holds ``<BASE_URL>/app``. The QR scanner inside the native app reads it, takes the server
address from it (it drops the path, see ``docs/api/ablaeufe.md``) and starts its login. The same
scanner reads the labels later. The server publishes no Universal Links or App Links (#290): iOS
and Android only open links of domains fixed when the app is built, and every club runs Tutti
under its own domain. The camera of
the phone therefore always opens the page ``/app`` in the browser, which tells how to install the
app and scan the code from there. Both routes are public: the address is no secret and the person
scanning is usually not logged in on the phone yet. Without the API (``OIDC_API_AUDIENCE`` empty)
there is no code: the page only says the app is switched off and the picture answers 404. The same
holds for a provider the apps cannot log in at (Authelia, see ``auth.providers.apps_can_log_in``):
there both pages say to use the browser instead.
"""

from functools import lru_cache

from fastapi import APIRouter, HTTPException, Request, status
from fastapi.responses import HTMLResponse, Response

from tutti.auth.providers import apps_can_log_in
from tutti.config import Settings
from tutti.links.qr import qr_svg
from tutti.templating import templates

SETUP_PATH = "/app"

router = APIRouter(prefix=SETUP_PATH, tags=["app"])

# The code only changes with BASE_URL, which needs a restart
QR_CACHE = "public, max-age=86400"


def setup_url(settings: Settings) -> str:
    """Builds the address the setup code holds.

    :param settings: App settings.
    :return: ``<BASE_URL>/app`` without a doubled slash.
    """
    return settings.base_url.rstrip("/") + SETUP_PATH


def app_enabled(settings: Settings) -> bool:
    """Tells whether the native app can log in here.

    That needs the API under ``/api/v1`` and a provider that accepts the redirect URI of the apps.

    :param settings: App settings.
    :return: ``True`` when ``OIDC_API_AUDIENCE`` is set and the provider can log in the apps.
    """
    return bool(settings.oidc_api_audience) and apps_can_log_in(settings.oidc_provider)


def app_unsupported(settings: Settings) -> bool:
    """Tells whether the API is on but the provider of this installation cannot log in the apps.

    The pages then point to the browser instead of "ask the operator", because switching the
    app on would not help.

    :param settings: App settings.
    :return: ``True`` when ``OIDC_API_AUDIENCE`` is set and the provider refuses the apps.
    """
    return bool(settings.oidc_api_audience) and not apps_can_log_in(settings.oidc_provider)


def setup_context(settings: Settings) -> dict[str, object]:
    """Collects what the profile page and ``/app`` show about the app.

    :param settings: App settings.
    :return: Template values ``app_enabled``, ``app_unsupported``, ``instance_name``,
        ``server_url``, ``setup_url`` and the store links.
    """
    return {
        "instance_name": settings.instance_name,
        "app_enabled": app_enabled(settings),
        "app_unsupported": app_unsupported(settings),
        "server_url": settings.base_url.rstrip("/"),
        "setup_url": setup_url(settings),
        "app_store_url": settings.app_store_url,
        "play_store_url": settings.play_store_url,
    }


@router.get("", response_class=HTMLResponse)
def setup_page(request: Request) -> HTMLResponse:
    """Explains a setup code scanned with the camera of the phone, with or without the app.

    :param request: Current request, its app holds the settings.
    :return: Rendered page, also without login.
    """
    settings: Settings = request.app.state.settings
    return templates.TemplateResponse(request, "app_setup.html", setup_context(settings))


@lru_cache(maxsize=4)
def setup_svg(url: str) -> bytes:
    """Draws the setup code once per address; the public route would redraw it on every call.

    :param url: Address the code holds.
    :return: The SVG document.
    """
    return qr_svg(url)


@router.get("/qr.svg", response_class=Response)
def setup_qr(request: Request) -> Response:
    """Draws the setup code of this server.

    :param request: Current request, its app holds the settings.
    :return: SVG of the code for ``<BASE_URL>/app``.
    :raises HTTPException: 404 while the app cannot log in here (API off or provider refuses it).
    """
    settings: Settings = request.app.state.settings
    if not app_enabled(settings):
        raise HTTPException(status.HTTP_404_NOT_FOUND)
    return Response(
        setup_svg(setup_url(settings)),
        media_type="image/svg+xml",
        headers={"Cache-Control": QR_CACHE},
    )
