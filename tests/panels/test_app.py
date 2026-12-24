"""The web app for the phones: called what the house is called, installable, and renamed from Admin."""

from __future__ import annotations

from typing import Any

from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.thesmarthome.panels.app import app_html, home_name, manifest
from custom_components.thesmarthome.panels.const import DOMAIN

from .test_init import panel  # noqa: F401 - the fixture


async def test_the_web_app_is_called_what_the_house_is_called(
    hass: HomeAssistant, panel: MockConfigEntry, hass_client_no_auth: Any  # noqa: F811
) -> None:
    await hass.config.async_update(location_name="Villa Ekbacken")
    client = await hass_client_no_auth()

    page = await client.get("/thesmarthome/")
    assert page.status == 200
    text = await page.text()
    assert "<title>Villa Ekbacken</title>" in text
    assert '<meta name="apple-mobile-web-app-title" content="Villa Ekbacken">' in text
    assert '<link rel="manifest" href="/thesmarthome/manifest.webmanifest">' in text
    assert "viewport-fit=cover" in text and "<thesmarthome-panel>" in text

    app = await (await client.get("/thesmarthome/manifest.webmanifest")).json(content_type=None)
    assert app["name"] == app["short_name"] == "Villa Ekbacken"
    assert app["start_url"] == app["scope"] == "/thesmarthome/" and app["display"] == "standalone"
    for icon in app["icons"]:
        assert (await client.get(icon["src"])).status == 200

    sw = await client.get("/thesmarthome/sw.js")
    assert sw.status == 200 and sw.headers["Service-Worker-Allowed"] == "/thesmarthome/"
    assert "showNotification" in await sw.text()
    assert (await client.get("/thesmarthome/assets/panel.js")).status == 200
    assert (await client.get("/thesmarthome/static/apple-touch-icon.png")).status == 200
    redirect = await client.get("/thesmarthome", allow_redirects=False)
    assert redirect.status == 302 and redirect.headers["Location"] == "/thesmarthome/"


async def test_the_name_is_changed_under_admin_and_reaches_every_screen(
    hass: HomeAssistant, panel: MockConfigEntry, hass_ws_client: Any, hass_read_only_access_token: str  # noqa: F811
) -> None:
    ws = await hass_ws_client(hass, hass_read_only_access_token)
    await ws.send_json({"id": 1, "type": f"{DOMAIN}/subscribe"})
    assert (await ws.receive_json())["success"]
    first = (await ws.receive_json())["event"]
    assert first["home_name"] == home_name(hass)

    # Only from an unlocked admin.
    await ws.send_json({"id": 2, "type": f"{DOMAIN}/admin/set_home_name", "name": "Sommarstugan"})
    assert (await ws.receive_json())["error"]["code"] == "locked"
    await ws.send_json({"id": 3, "type": f"{DOMAIN}/admin/unlock", "code": "0000"})
    assert (await ws.receive_json())["result"] == {"ok": True}

    await ws.send_json({"id": 4, "type": f"{DOMAIN}/admin/set_home_name", "name": "  Sommarstugan "})
    msgs = [await ws.receive_json(), await ws.receive_json()]
    result = next(m for m in msgs if m["type"] == "result")
    event = next(m for m in msgs if m["type"] == "event")
    assert result["result"] == {"name": "Sommarstugan"}
    assert hass.config.location_name == "Sommarstugan"
    assert event["event"]["home_name"] == "Sommarstugan"  # the panels and phones hear it at once

    await ws.send_json({"id": 5, "type": f"{DOMAIN}/admin/set_home_name", "name": ""})
    assert (await ws.receive_json())["error"]["code"] == "invalid_format"


async def test_a_house_without_a_name(hass: HomeAssistant) -> None:
    await hass.config.async_update(location_name="Home")  # Home Assistant's own default
    assert home_name(hass) == "Hemma"
    assert manifest("Hemma")["icons"][2]["purpose"] == "maskable"


def test_the_name_is_escaped_in_the_page() -> None:
    page = app_html('<head>\n<meta charset="utf-8">\n<meta name="viewport" content="width=device-width, user-scalable=no">\n<title>x</title>', 'Hus "<A&B>"')
    assert "<title>Hus &quot;&lt;A&amp;B&gt;&quot;</title>" in page and "<A&B>" not in page
