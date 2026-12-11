# SPDX-License-Identifier: AGPL-3.0-or-later
"""Routes and helpers of the interface shell: theme stylesheet, web manifest, accent and color mode.

The accent is chosen by each user under "Mein Profil" from the fixed palette and stored at the
user, so it is the same on every device. Without a choice the ``ACCENT`` of the installation
applies.

The color mode (light, dark or system) lives in a cookie. The base layout reads it on the server
and sets ``data-bs-theme`` on ``<html>``, so pages do not flash light before a script runs. For
"system" a small external script (``static/js/theme.js``) follows ``prefers-color-scheme``.

Favicon and touch icons are static files per accent under ``static/icons/<accent>/``, built by
``scripts/build_icons.py``. The web manifest names the PNGs of one accent; its address carries the
accent, because browsers fetch the manifest without the session cookie.
"""

import hashlib
import json
from typing import Annotated, Literal

from fastapi import APIRouter, Form, HTTPException, Request, Response, status
from fastapi.responses import RedirectResponse

from tutti.auth.session import CurrentUser, safe_next_path
from tutti.db import DbSession
from tutti.flash import flash
from tutti.i18n import LANGUAGE_COOKIE, LANGUAGE_MAX_AGE_SECONDS, SUPPORTED, _
from tutti.palette import ACCENTS, accent_by_key
from tutti.static_assets import REVALIDATE, STATIC_DIR, versioned_static_url
from tutti.theme import NEUTRAL_LIGHT, theme_css

COLOR_MODE_COOKIE = "tutti_color_mode"
COLOR_MODES = ("light", "dark", "system")
DEFAULT_COLOR_MODE = "system"
# Icons of the manifest: file name in static/icons/<accent>/ and edge length
MANIFEST_ICONS = (("icon-192.png", 192), ("icon-512.png", 512))
# One year: the choice is a preference, not a secret, and should survive the 24 hour session
COLOR_MODE_MAX_AGE_SECONDS = 365 * 24 * 60 * 60

router = APIRouter()


def color_mode(request: Request) -> str:
    """Reads the color mode of the viewer from the cookie.

    :param request: Current request.
    :return: ``light``, ``dark`` or ``system``; unknown values fall back to ``system``.
    """
    value = request.cookies.get(COLOR_MODE_COOKIE, DEFAULT_COLOR_MODE)
    return value if value in COLOR_MODES else DEFAULT_COLOR_MODE


def accent_key(request: Request) -> str:
    """Returns the accent of the interface for this request.

    The own choice of a logged-in user wins, everyone else sees the default of the installation.
    A key that left the palette since it was stored falls back to petrol.

    :param request: Current request.
    :return: Key of a palette accent.
    """
    user = getattr(request.state, "user", None)
    chosen = getattr(user, "accent", None)
    return accent_by_key(chosen or request.app.state.settings.accent).key


def link_preview(request: Request) -> dict[str, str]:
    """Returns the values of the Open Graph and Twitter tags in the head of every page (#589).

    Messengers fetch a link without a login, so the values are the same generic ones for every
    page and every viewer: name of the installation, a fixed description and the app icon. Page
    titles, group names and the query string (it may hold tokens) never get in.

    :param request: Current request; only its path and the settings are used.
    :return: ``site_name``, ``description`` (translated), ``image`` (the 512 px icon in the
        accent of the installation) and ``url``, all absolute through ``BASE_URL``.
    """
    settings = request.app.state.settings
    base_url = settings.base_url.rstrip("/")
    accent = accent_by_key(settings.accent).key
    icon_path = f"icons/{accent}/icon-512.png"
    icon = versioned_static_url(
        request.app.url_path_for("static", path=icon_path), STATIC_DIR, icon_path
    )
    return {
        "site_name": settings.instance_name,
        "description": _(
            "Tutti: Vereinsverwaltung für Musikvereine. Noten, Inventar und mehr in einer "
            "modernen Oberfläche."
        ),
        "image": f"{base_url}{icon}",
        "url": f"{base_url}{request.url.path}",
    }


# Registered first: "swatches" would otherwise be taken for the key of the next route
@router.get("/theme/swatches.css")
def swatch_stylesheet(request: Request) -> Response:
    """Serves the colors of the accent choice as CSS, since the CSP forbids inline styles.

    :param request: Current request, for ``If-None-Match``.
    :return: Stylesheet with one rule per accent of the palette, or 304.
    """
    css = "".join(
        f'.nw-swatch[data-accent="{accent.key}"] {{ background: {accent.color}; }}\n'
        for accent in ACCENTS
    )
    etag = '"' + hashlib.sha256(css.encode()).hexdigest()[:16] + '"'
    headers = {"ETag": etag, "Cache-Control": REVALIDATE}
    if request.headers.get("if-none-match") == etag:
        return Response(status_code=status.HTTP_304_NOT_MODIFIED, headers=headers)
    return Response(css, media_type="text/css", headers=headers)


def cacheable(request: Request, body: str, media_type: str) -> Response:
    """Answers with a text body and an ETag, or 304 when the browser already has this version.

    :param request: Current request, for ``If-None-Match``.
    :param body: Content to send.
    :param media_type: Media type of the content.
    :return: The content, or an empty 304.
    """
    etag = '"' + hashlib.sha256(body.encode()).hexdigest()[:16] + '"'
    headers = {"ETag": etag, "Cache-Control": REVALIDATE}
    if request.headers.get("if-none-match") == etag:
        return Response(status_code=status.HTTP_304_NOT_MODIFIED, headers=headers)
    return Response(body, media_type=media_type, headers=headers)


@router.get("/theme/{key}.css")
def theme_stylesheet(key: str, request: Request) -> Response:
    """Serves the design tokens of one accent for light and dark mode.

    :param key: Key of the accent; unknown keys get the default accent.
    :param request: Current request, for ``If-None-Match``.
    :return: Stylesheet, or 304 when the browser already has this version.
    """
    return cacheable(request, theme_css(key), "text/css")


@router.get("/manifest/{key}.webmanifest")
def web_manifest(key: str, request: Request) -> Response:
    """Serves the web app manifest, so Tutti can sit on the home screen of an iPad or phone.

    The icons are those of the accent in the address. The page links the accent of the user, and
    the manifest needs no login, because browsers fetch it without the session cookie.

    :param key: Key of the accent; unknown keys get the default accent.
    :param request: Current request, for ``If-None-Match``.
    :return: Manifest as JSON, or 304 when the browser already has this version.
    """
    accent = accent_by_key(key)
    manifest = {
        "name": "Tutti: Vereinsverwaltung",
        "short_name": "Tutti",
        "description": "Notenarchiv und Setlists",
        "lang": "de",
        "start_url": "/",
        "scope": "/",
        "display": "standalone",
        "background_color": NEUTRAL_LIGHT["bg"],
        "theme_color": NEUTRAL_LIGHT["bg-2"],
        "icons": [
            {
                "src": versioned_static_url(
                    f"/static/icons/{accent.key}/{name}", STATIC_DIR, f"icons/{accent.key}/{name}"
                ),
                "sizes": f"{size}x{size}",
                "type": "image/png",
                "purpose": "any",
            }
            for name, size in MANIFEST_ICONS
        ],
    }
    return cacheable(request, json.dumps(manifest, indent=2), "application/manifest+json")


@router.post("/color-mode")
def set_color_mode(
    mode: Annotated[Literal["light", "dark", "system"], Form()],
    next_path: Annotated[str, Form(alias="next")] = "/",
) -> RedirectResponse:
    """Stores the chosen color mode in a cookie and returns to the page it was chosen on.

    :param mode: ``light``, ``dark`` or ``system``.
    :param next_path: Local path to return to.
    :return: Redirect back to the page.
    """
    response = RedirectResponse(safe_next_path(next_path), status_code=status.HTTP_303_SEE_OTHER)
    response.set_cookie(
        COLOR_MODE_COOKIE,
        mode,
        max_age=COLOR_MODE_MAX_AGE_SECONDS,
        httponly=True,
        samesite="lax",
    )
    return response


@router.post("/language")
def set_language(
    language: Annotated[Literal["auto", "de", "en"], Form()],
    next_path: Annotated[str, Form(alias="next")] = "/",
) -> RedirectResponse:
    """Stores the language chosen in the user menu in a cookie (#559).

    "auto" removes the cookie, the browser's language then decides again (see ``tutti.i18n``).
    A cookie and not the account, like the color mode: the choice also holds on the login page.

    :param language: ``auto``, ``de`` or ``en``.
    :param next_path: Local path to return to.
    :return: Redirect back to the page.
    """
    response = RedirectResponse(safe_next_path(next_path), status_code=status.HTTP_303_SEE_OTHER)
    if language == "auto":
        response.delete_cookie(LANGUAGE_COOKIE, httponly=True, samesite="lax")
    else:
        response.set_cookie(
            LANGUAGE_COOKIE,
            language,
            max_age=LANGUAGE_MAX_AGE_SECONDS,
            httponly=True,
            samesite="lax",
        )
    return response


def language_choice(request: Request) -> str:
    """Reads what the user chose in the language menu.

    :param request: Current request.
    :return: ``de`` or ``en``, or ``auto`` when the browser decides.
    """
    value = request.cookies.get(LANGUAGE_COOKIE, "auto")
    return value if value in SUPPORTED else "auto"


@router.post("/me/accent")
def set_accent(
    request: Request,
    user: CurrentUser,
    db: DbSession,
    accent: Annotated[str, Form()],
    next_path: Annotated[str, Form(alias="next")] = "/",
) -> RedirectResponse:
    """Stores the accent the user chose, for all their devices.

    :param request: Current request, the message is queued in its session.
    :param user: Logged-in user.
    :param db: Database session of the request.
    :param accent: Key of an accent of the palette.
    :param next_path: Local path to return to.
    :return: Redirect back to the page.
    :raises HTTPException: 400 when the key is not in the palette.
    """
    if accent not in {entry.key for entry in ACCENTS}:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, _("Diese Farbe gibt es nicht."))
    user.accent = accent
    db.commit()
    flash(request, _("Farbe gespeichert."))
    return RedirectResponse(safe_next_path(next_path), status_code=status.HTTP_303_SEE_OTHER)
