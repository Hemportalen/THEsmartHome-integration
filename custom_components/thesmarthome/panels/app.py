"""The web app for the phones, at /thesmarthome/: the house in your pocket.

The same UI as the wall panels, at the phone's own size, added to the home screen
from the phone's browser ("Lägg till på hemskärmen"). It is called what the house is
called: Home Assistant's name for the home (set when Home Assistant was installed, and
changed under Admin › Huset on the admin panel), with the house's icon. Each person
logs in with their own Home Assistant account, once.

    GET /thesmarthome/                       the app (the panel UI in phone mode)
    GET /thesmarthome/manifest.webmanifest   its name and icons, for the home screen
    GET /thesmarthome/sw.js                  its service worker: installing, and the
                                             house's notifications (HTML5 web push)
    GET /thesmarthome/static/...             the icons
    GET /thesmarthome/assets/...             the UI itself (the same files as the panels)

Nothing here is secret: the app logs in to Home Assistant like the normal frontend
and talks over the websocket API.
"""

from __future__ import annotations

import html
from pathlib import Path

from aiohttp import web

from homeassistant.components.http import HomeAssistantView, StaticPathConfig
from homeassistant.core import HomeAssistant

from .const import FRONTEND_DIR

APP_URL = "/thesmarthome"
APP_DIR = FRONTEND_DIR / "app"
BACKGROUND = "#0F1316"
DEFAULT_NAME = "Hemma"


def home_name(hass: HomeAssistant) -> str:
    """The house's name: Home Assistant's name for the home ("Home" until someone names it)."""
    name = (hass.config.location_name or "").strip()
    return name if name and name != "Home" else DEFAULT_NAME


def app_html(panel_html: str, name: str) -> str:
    """The panel page as the web app: the house's name, icon and home screen settings."""
    title = html.escape(name)
    head = "\n".join(
        [
            f'<link rel="manifest" href="{APP_URL}/manifest.webmanifest">',
            f'<link rel="icon" type="image/png" href="{APP_URL}/static/icon-192.png">',
            f'<link rel="apple-touch-icon" href="{APP_URL}/static/apple-touch-icon.png">',
            '<meta name="mobile-web-app-capable" content="yes">',
            '<meta name="apple-mobile-web-app-capable" content="yes">',
            '<meta name="apple-mobile-web-app-status-bar-style" content="black-translucent">',
            f'<meta name="apple-mobile-web-app-title" content="{title}">',
            f'<meta name="theme-color" content="{BACKGROUND}">',
        ]
    )
    page = panel_html.replace('<meta charset="utf-8">', f'<meta charset="utf-8">\n{head}', 1)
    start, end = page.find("<title>"), page.find("</title>")
    if start != -1 and end > start:
        page = page[:start] + f"<title>{title}</title>" + page[end + len("</title>") :]
    # Under the notch and the home bar too (the UI keeps its own margins there).
    return page.replace("user-scalable=no", "user-scalable=no, viewport-fit=cover", 1)


def manifest(name: str) -> dict:
    return {
        "id": f"{APP_URL}/",
        "name": name,
        "short_name": name,
        "lang": "sv",
        "start_url": f"{APP_URL}/",
        "scope": f"{APP_URL}/",
        "display": "standalone",
        "orientation": "portrait",
        "background_color": BACKGROUND,
        "theme_color": BACKGROUND,
        "icons": [
            {"src": f"{APP_URL}/static/icon-192.png", "sizes": "192x192", "type": "image/png"},
            {"src": f"{APP_URL}/static/icon-512.png", "sizes": "512x512", "type": "image/png"},
            {"src": f"{APP_URL}/static/icon-maskable-512.png", "sizes": "512x512", "type": "image/png", "purpose": "maskable"},
        ],
    }


class AppIndexView(HomeAssistantView):
    """The web app's page, with the house's name."""

    url = APP_URL + "/"
    name = "thesmarthome:app"
    requires_auth = False

    def __init__(self, panel_html: str) -> None:
        self._html = panel_html

    async def get(self, request: web.Request) -> web.Response:
        hass = request.app["hass"]
        return web.Response(
            text=app_html(self._html, home_name(hass)), content_type="text/html", headers={"Cache-Control": "no-cache"}
        )


class AppRedirectView(HomeAssistantView):
    """/thesmarthome without the slash."""

    url = APP_URL
    name = "thesmarthome:app_redirect"
    requires_auth = False

    async def get(self, request: web.Request) -> web.Response:
        raise web.HTTPFound(APP_URL + "/")


class AppManifestView(HomeAssistantView):
    url = APP_URL + "/manifest.webmanifest"
    name = "thesmarthome:app_manifest"
    requires_auth = False

    async def get(self, request: web.Request) -> web.Response:
        return web.json_response(
            manifest(home_name(request.app["hass"])),
            content_type="application/manifest+json",
            headers={"Cache-Control": "no-cache"},
        )


class AppServiceWorkerView(HomeAssistantView):
    url = APP_URL + "/sw.js"
    name = "thesmarthome:app_sw"
    requires_auth = False

    def __init__(self, path: Path) -> None:
        self._path = path

    async def get(self, request: web.Request) -> web.Response:
        if not self._path.is_file():
            raise web.HTTPNotFound
        return web.FileResponse(
            self._path,
            headers={"Content-Type": "text/javascript", "Cache-Control": "no-cache", "Service-Worker-Allowed": APP_URL + "/"},
        )


async def async_register(hass: HomeAssistant, panel_html: str) -> None:
    hass.http.register_view(AppIndexView(panel_html))
    hass.http.register_view(AppRedirectView())
    hass.http.register_view(AppManifestView())
    hass.http.register_view(AppServiceWorkerView(APP_DIR / "sw.js"))
    await hass.http.async_register_static_paths(
        [
            StaticPathConfig(APP_URL + "/static", str(APP_DIR), cache_headers=False),
            StaticPathConfig(APP_URL + "/assets", str(FRONTEND_DIR / "assets"), cache_headers=True),
        ]
    )
