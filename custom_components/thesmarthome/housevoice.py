"""The house's own voice in Home Assistant: one natural voice for every assistant.

THEaiBrain keeps the source voice and the versions (THEaiBrain/theaibrain/housevoice.py).
The voice is made in Google Colab (THEsmartHome-apps: theaibrain/colab/train_house_voice.ipynb).
This module is Home Assistant's part:

- start: asks THEaiBrain for a ticket, with the house's rooms and people (the voice is
  taught to say them), and shows a notification with the notebook's link and a code;
- the notebook's way back, with the ticket as the key (like the wake word, colab.py):

      GET  /api/thesmarthome/housevoice/package?ticket=
      POST /api/thesmarthome/housevoice/progress?ticket=
      POST /api/thesmarthome/housevoice/failed?ticket=
      POST /api/thesmarthome/housevoice/result?ticket=&part=&parts=   the voice, a few MB a part

- install: when a version comes back it is put in Piper's folder (/share/piper, where
  the Piper app looks for voices of its own) and Piper is restarted. When the full
  training is done (not after the trial) every assistant that speaks with Piper gets
  it as its voice, so Assist, the conversation assistant and the full-duplex
  conversation all sound the same.
- until then every assistant that speaks with Piper and has no voice of its own gets
  Alma (sv_SE-alma-medium), the house's standard voice; the Piper app fetches it. The
  Piper app gets Alma and the house's tempo and liveliness (chosen by ear in the
  conversation test: a little slower, livelier), where its settings are still its own.
"""

from __future__ import annotations

import hmac
import logging
from pathlib import Path
from typing import Any

from aiohttp import web
from homeassistant.components import persistent_notification
from homeassistant.components.http import HomeAssistantView
from homeassistant.const import EVENT_HOMEASSISTANT_STARTED
from homeassistant.core import Event, HomeAssistant, ServiceCall, ServiceResponse, SupportsResponse, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import area_registry as ar
import voluptuous as vol

from .colab import external_url
from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)
VOICE = "sv_SE-huset-medium"
STANDARD_VOICE = "sv_SE-alma-medium"
# The Piper app's own settings, and what the house uses instead: 90 % tempo, the most
# varied tone and rhythm the conversation test offers.
PIPER_SHIPPED = {"voice": "en_US-lessac-medium", "length_scale": 1.0, "noise_scale": 0.667, "noise_w": 0.333}
PIPER_STANDARD = {"voice": STANDARD_VOICE, "length_scale": 1.11, "noise_scale": 1.0, "noise_w": 1.2}
NOTEBOOK = (
    "https://colab.research.google.com/github/Hemportalen/THEsmartHome-apps/blob/main/theaibrain/colab/train_house_voice.ipynb"
)
NOTIFICATION = f"{DOMAIN}_housevoice"
VIEW_URL = "/api/thesmarthome/housevoice/{step}"
STEPS = {"package": "GET", "progress": "POST", "failed": "POST", "result": "POST"}
MAX_PART = 4 * 1024 * 1024
PIPER_DIRS = (Path("/share/piper"),)
PIPER_ADDONS = ("core_piper",)
DATA = "housevoice"
SERVICE_TRAIN = "train_house_voice"


def code(url: str, ticket: str) -> str:
    import base64  # noqa: PLC0415
    import json  # noqa: PLC0415

    data = json.dumps({"url": url.rstrip("/"), "ticket": ticket, "kind": "voice"}, separators=(",", ":"))
    return base64.urlsafe_b64encode(data.encode()).decode().rstrip("=")


def _brain(hass: HomeAssistant):
    from .get_to_know import _brain as brain  # noqa: PLC0415 - avoids an import cycle

    return brain(hass)


class HouseVoice:
    """Follows the brain's house voice and installs each version that comes back."""

    def __init__(self, hass: HomeAssistant) -> None:
        self.hass = hass
        self.status: dict[str, Any] = {"state": "idle"}

    def _need_brain(self):
        brain = _brain(self.hass)
        if brain is None:
            raise HomeAssistantError("THEaiBrain is not set up")
        return brain

    async def refresh(self) -> dict[str, Any]:
        self.status = await self._need_brain().request("GET", "/housevoice")
        return self.status

    async def set_recording(self, pcm_or_wav: bytes, name: str, consent: bool) -> dict[str, Any]:
        from urllib.parse import quote  # noqa: PLC0415

        query = f"name={quote(name)}&consent={'1' if consent else '0'}"
        self.status = await self._need_brain().request_bytes("POST", f"/housevoice/source?{query}", pcm_or_wav)
        return self.status

    async def use_builtin(self) -> dict[str, Any]:
        self.status = await self._need_brain().request("POST", "/housevoice/source?builtin=1")
        return self.status

    async def start(self) -> dict[str, Any]:
        """A ticket for the notebook, and the notification with the link and the code."""
        rooms = [area.name for area in ar.async_get(self.hass).async_list_areas()]
        people = [s.attributes.get("friendly_name") or s.name for s in self.hass.states.async_all("person")]
        self.status = await self._need_brain().request("POST", "/housevoice/train", {"rooms": rooms, "people": people})
        if self.status.get("ticket"):
            notify(self.hass, self.status["ticket"])
        return self.status

    async def received(self, status: dict[str, Any]) -> None:
        """A version came back from the notebook: put it in Piper; the full one becomes every assistant's voice."""
        self.status = status
        try:
            await self.install(make_default=status.get("state") == "done")
        except Exception:  # noqa: BLE001 - the voice stays in the brain; it can be installed again
            _LOGGER.exception("Could not install the house's voice")
        if status.get("state") == "done":
            persistent_notification.async_dismiss(self.hass, NOTIFICATION)

    async def install(self, make_default: bool) -> Path | None:
        brain = self._need_brain()
        onnx = await brain.request_file("/housevoice/voice?file=onnx")
        config = await brain.request_file("/housevoice/voice?file=json")
        folder = next((d for d in PIPER_DIRS if d.parent.exists()), None)
        if folder is None:
            _LOGGER.warning("No folder for Piper's own voices (%s): the house's voice is kept in THEaiBrain", PIPER_DIRS)
            return None

        def write() -> None:
            folder.mkdir(parents=True, exist_ok=True)
            (folder / f"{VOICE}.onnx").write_bytes(onnx)
            (folder / f"{VOICE}.onnx.json").write_bytes(config)

        await self.hass.async_add_executor_job(write)
        await self._restart_piper()
        if make_default:
            await set_pipelines(self.hass)
        return folder


    async def _restart_piper(self) -> None:
        """The Piper app reads its own voices when it starts."""
        if not self.hass.services.has_service("hassio", "addon_restart"):
            return
        for addon in PIPER_ADDONS:
            try:
                await self.hass.services.async_call("hassio", "addon_restart", {"addon": addon}, blocking=True)
                return
            except Exception as err:  # noqa: BLE001 - not installed under that name
                _LOGGER.debug("Could not restart %s: %s", addon, err)


async def set_pipelines(hass: HomeAssistant, voice: str = VOICE, *, only_unset: bool = False) -> int:
    """Every assistant that speaks with Piper gets the voice (only those without a voice, if only_unset)."""
    if "assist_pipeline" not in hass.config.components:
        return 0
    from homeassistant.components import assist_pipeline  # noqa: PLC0415

    changed = 0
    for pipeline in assist_pipeline.async_get_pipelines(hass):
        engine = pipeline.tts_engine or ""
        if "piper" not in engine or pipeline.tts_voice == voice or (only_unset and pipeline.tts_voice):
            continue
        await assist_pipeline.async_update_pipeline(hass, pipeline, tts_voice=voice)
        changed += 1
    return changed


async def standard_voice(hass: HomeAssistant) -> int:
    """Alma for every assistant with Piper that has no voice chosen, until the house has its own."""
    return await set_pipelines(hass, STANDARD_VOICE, only_unset=True)


async def standard_piper(hass: HomeAssistant) -> bool:
    """The Piper app gets Alma, the house's tempo and liveliness: only settings nobody has changed."""
    if "hassio" not in hass.config.components:
        return False
    from homeassistant.components.hassio import AddonManager, AddonState  # noqa: PLC0415

    for slug in PIPER_ADDONS:
        manager = AddonManager(hass, _LOGGER, "Piper", slug)
        try:
            info = await manager.async_get_addon_info()
        except Exception as err:  # noqa: BLE001 - not installed under that name
            _LOGGER.debug("No Piper app %s: %s", slug, err)
            continue
        if info.state == AddonState.NOT_INSTALLED:
            continue
        options = dict(info.options)
        changes = {key: value for key, value in PIPER_STANDARD.items() if options.get(key, PIPER_SHIPPED[key]) == PIPER_SHIPPED[key]}
        if not changes:
            return False
        await manager.async_set_addon_options({**options, **changes})
        if info.state == AddonState.RUNNING:
            await manager.async_restart_addon()
        _LOGGER.info("The Piper app now speaks with the house's standard voice: %s", changes)
        return True
    return False


def tracker(hass: HomeAssistant) -> HouseVoice:
    data = hass.data.setdefault(DOMAIN, {})
    if DATA not in data:
        data[DATA] = HouseVoice(hass)
    return data[DATA]


@callback
def notify(hass: HomeAssistant, ticket: str) -> None:
    url = external_url(hass)
    if url is None:
        message = (
            "Husets röst görs i Google Colab, men Colab når inte Home Assistant: det har ingen adress på internet. "
            "Slå på Home Assistant Cloud, eller ange en extern adress under Inställningar → System → Nätverk, "
            "och starta sedan träningen igen."
        )
    else:
        message = (
            "THEaiBrain gör husets egen röst i Google Colab.\n\n"
            f"1. Öppna [anteckningsboken i Colab]({NOTEBOOK}) och logga in med ditt Google-konto.\n"
            "2. Klistra in koden nedan i den första rutan.\n"
            "3. Välj **Körning → Kör alla** och godkänn Google Drive, där arbetet sparas.\n\n"
            f"```\n{code(url, ticket)}\n```\n\n"
            "Det tar många timmar. Stannar Colab kör du anteckningsboken igen med samma kod, så fortsätter den. "
            "En första version kommer hit efter några timmar så att du kan lyssna. Koden gäller i två veckor. "
            "Inspelningen av rösten skickas till Google under arbetet."
        )
    persistent_notification.async_create(hass, message, title="Husets röst · Google Colab", notification_id=NOTIFICATION)


class HouseVoiceView(HomeAssistantView):
    """The notebook's way back to THEaiBrain, with the ticket as the key."""

    url = VIEW_URL
    name = "api:thesmarthome:housevoice"
    requires_auth = False

    def __init__(self, hass: HomeAssistant) -> None:
        self.hass = hass

    async def _ticket(self, request: web.Request, step: str, method: str) -> tuple[Any, str]:
        if STEPS.get(step) != method:
            raise web.HTTPNotFound()
        follow = tracker(self.hass)
        ticket = request.query.get("ticket", "")
        if not follow.status.get("ticket"):
            try:
                await follow.refresh()
            except HomeAssistantError as err:
                raise web.HTTPServiceUnavailable(text=str(err)) from err
        current = str(follow.status.get("ticket") or "")
        if not current or not ticket or not hmac.compare_digest(current, ticket):
            raise web.HTTPForbidden(text="This code is no longer valid. Start the training of the house's voice again.")
        brain = _brain(self.hass)
        if brain is None:
            raise web.HTTPServiceUnavailable(text="THEaiBrain is not set up")
        return brain, f"ticket={ticket}"

    async def get(self, request: web.Request, step: str) -> web.Response:
        brain, query = await self._ticket(request, step, "GET")
        try:
            body = await brain.request_file(f"/housevoice/colab/package?{query}")
        except HomeAssistantError as err:
            raise web.HTTPBadGateway(text=str(err)) from err
        return web.Response(body=body, content_type="application/zip", headers={"Content-Disposition": 'attachment; filename="husets-rost.zip"'})

    async def post(self, request: web.Request, step: str) -> web.Response:
        brain, query = await self._ticket(request, step, "POST")
        follow = tracker(self.hass)
        try:
            if step == "result":
                part, parts = int(request.query.get("part", "0")), int(request.query.get("parts", "1"))
                body = await request.content.read(MAX_PART + 1)
                if len(body) > MAX_PART:
                    raise web.HTTPRequestEntityTooLarge(max_size=MAX_PART, actual_size=len(body))
                status = await brain.request_bytes("POST", f"/housevoice/colab/result?{query}&part={part}&parts={parts}", body)
                if "version" in status:  # the last part: the voice is put together
                    self.hass.async_create_task(follow.received(status))
                    return self.json({"ok": True, "version": status.get("version"), "state": status.get("state")})
                return self.json({"ok": True, "part": part})
            data = await request.json()
            await brain.request("POST", f"/housevoice/colab/{step}?{query}", data if isinstance(data, dict) else {})
        except HomeAssistantError as err:
            raise web.HTTPBadGateway(text=str(err)) from err
        except ValueError as err:
            raise web.HTTPBadRequest(text="not json") from err
        try:
            await follow.refresh()
        except HomeAssistantError:
            pass
        return self.json({"ok": True})


def _public(status: dict[str, Any]) -> dict[str, Any]:
    """The status without the ticket (it is the notebook's key)."""
    return {k: v for k, v in status.items() if k != "ticket"}


@callback
def register(hass: HomeAssistant) -> None:
    data = hass.data.setdefault(DOMAIN, {})
    if not data.get("housevoice_view"):
        hass.http.register_view(HouseVoiceView(hass))
        data["housevoice_view"] = True

    async def started(_event: Event | None = None) -> None:
        try:
            await standard_piper(hass)
            await standard_voice(hass)
        except Exception as err:  # noqa: BLE001 - the assistants keep the voice they have
            _LOGGER.warning("Could not give the assistants the standard voice: %s", err)

    if hass.is_running:
        hass.async_create_task(started())
    else:
        hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STARTED, started)

    async def train(call: ServiceCall) -> ServiceResponse:
        follow = tracker(hass)
        if call.data.get("source") == "chatterbox":
            await follow.use_builtin()
        return _public(await follow.start())

    if not hass.services.has_service(DOMAIN, SERVICE_TRAIN):
        hass.services.async_register(
            DOMAIN,
            SERVICE_TRAIN,
            train,
            schema=vol.Schema({vol.Optional("source", default="recording"): vol.In(["recording", "chatterbox"])}),
            supports_response=SupportsResponse.OPTIONAL,
        )
