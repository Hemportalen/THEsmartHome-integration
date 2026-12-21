"""The house's own voice: the notification, the notebook's way back, and the voice put in Piper for every assistant."""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

from homeassistant.core import HomeAssistant
from homeassistant.helpers import area_registry as ar
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

from custom_components.thesmarthome import housevoice
from custom_components.thesmarthome.const import DOMAIN

from .test_brain_link import URL, _setup, brain

TICKET = "en-hemlig-biljett-for-husets-rost"


async def test_the_house_voice_from_notebook_to_piper(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, hass_client_no_auth, tmp_path
) -> None:
    hass.config.external_url = "https://hus.example.com"
    brain(aioclient_mock, None)
    await _setup(hass)
    ar.async_get(hass).async_create("Kök/vardagsrum")
    hass.states.async_set("person.robert", "home", {"friendly_name": "Robert"})

    # Start: the brain gets the rooms and people, the notification has the link and the code (kind voice).
    aioclient_mock.post(f"{URL}/housevoice/source?builtin=1", json={"state": "idle", "source": {"kind": "chatterbox"}})
    aioclient_mock.post(f"{URL}/housevoice/train", json={"state": "colab", "stage": "dataset", "ticket": TICKET})
    with patch.object(housevoice.persistent_notification, "async_create") as notify:
        response = await hass.services.async_call(DOMAIN, "train_house_voice", {"source": "chatterbox"}, blocking=True, return_response=True)
    assert response == {"state": "colab", "stage": "dataset"}
    sent = next(c for c in aioclient_mock.mock_calls if str(c[1]).endswith("/housevoice/train"))[2]
    assert "Kök/vardagsrum" in sent["rooms"] and sent["people"] == ["Robert"]
    message = notify.call_args[0][1]
    assert housevoice.NOTEBOOK in message and housevoice.code("https://hus.example.com", TICKET) in message

    # The notebook's way back: the ticket is the key.
    client = await hass_client_no_auth()
    assert (await client.get("/api/thesmarthome/housevoice/package?ticket=fel")).status == 403
    assert (await client.get(f"/api/thesmarthome/housevoice/nothing?ticket={TICKET}")).status == 404
    aioclient_mock.get(f"{URL}/housevoice/colab/package?ticket={TICKET}", content=b"PK-zip")
    response = await client.get(f"/api/thesmarthome/housevoice/package?ticket={TICKET}")
    assert response.status == 200 and await response.read() == b"PK-zip"

    aioclient_mock.post(f"{URL}/housevoice/colab/progress?ticket={TICKET}", json={"ok": True})
    aioclient_mock.get(f"{URL}/housevoice", json={"state": "running", "stage": "dataset", "progress": 0.3, "ticket": TICKET})
    assert (await client.post(f"/api/thesmarthome/housevoice/progress?ticket={TICKET}", json={"stage": "dataset", "progress": 0.3})).status == 200
    assert housevoice.tracker(hass).status["progress"] == 0.3

    # The voice in two parts: the first is only passed on, the last puts it together and it goes to Piper.
    aioclient_mock.post(f"{URL}/housevoice/colab/result?ticket={TICKET}&part=0&parts=2", json={"ok": True, "part": 0})
    aioclient_mock.post(f"{URL}/housevoice/colab/result?ticket={TICKET}&part=1&parts=2", json={"state": "done", "version": 2})
    aioclient_mock.get(f"{URL}/housevoice/voice?file=onnx", content=b"ONNX")
    aioclient_mock.get(f"{URL}/housevoice/voice?file=json", text='{"dataset": "sv_SE-huset-medium"}')
    piper = tmp_path / "share" / "piper"
    (tmp_path / "share").mkdir()
    with patch.object(housevoice, "PIPER_DIRS", (piper,)), patch.object(housevoice, "set_pipelines", AsyncMock(return_value=1)) as pipelines, patch.object(
        housevoice.persistent_notification, "async_dismiss"
    ) as dismiss:
        assert (await (await client.post(f"/api/thesmarthome/housevoice/result?ticket={TICKET}&part=0&parts=2", data=b"PK-1")).json()) == {"ok": True, "part": 0}
        answer = await (await client.post(f"/api/thesmarthome/housevoice/result?ticket={TICKET}&part=1&parts=2", data=b"PK-2")).json()
        await hass.async_block_till_done()
    assert answer == {"ok": True, "version": 2, "state": "done"}
    assert (piper / "sv_SE-huset-medium.onnx").read_bytes() == b"ONNX"
    assert (piper / "sv_SE-huset-medium.onnx.json").exists()
    pipelines.assert_awaited_once()
    dismiss.assert_called_once()


async def test_every_assistant_with_piper_gets_the_house_voice(hass: HomeAssistant) -> None:
    from types import SimpleNamespace
    import sys

    piper = SimpleNamespace(id="a", tts_engine="tts.piper", tts_voice="sv_SE-nst-medium")
    cloud = SimpleNamespace(id="b", tts_engine="tts.home_assistant_cloud", tts_voice="sv-SE-SofieNeural")
    done = SimpleNamespace(id="c", tts_engine="tts.piper", tts_voice=housevoice.VOICE)
    update = AsyncMock()
    fake = SimpleNamespace(async_get_pipelines=lambda _hass: [piper, cloud, done], async_update_pipeline=update)
    hass.config.components.add("assist_pipeline")
    with patch.dict(sys.modules, {"homeassistant.components.assist_pipeline": fake}), patch("homeassistant.components.assist_pipeline", fake, create=True):
        assert await housevoice.set_pipelines(hass) == 1
    update.assert_awaited_once_with(hass, piper, tts_voice=housevoice.VOICE)


async def test_alma_is_the_standard_voice_until_the_house_has_its_own(hass: HomeAssistant) -> None:
    from types import SimpleNamespace
    import sys

    unset = SimpleNamespace(id="a", tts_engine="tts.piper", tts_voice=None)
    chosen = SimpleNamespace(id="b", tts_engine="tts.piper", tts_voice="sv_SE-nst-medium")
    cloud = SimpleNamespace(id="c", tts_engine="tts.home_assistant_cloud", tts_voice=None)
    update = AsyncMock()
    fake = SimpleNamespace(async_get_pipelines=lambda _hass: [unset, chosen, cloud], async_update_pipeline=update)
    hass.config.components.add("assist_pipeline")
    with patch.dict(sys.modules, {"homeassistant.components.assist_pipeline": fake}), patch("homeassistant.components.assist_pipeline", fake, create=True):
        assert await housevoice.standard_voice(hass) == 1
    assert housevoice.STANDARD_VOICE == "sv_SE-alma-medium"
    update.assert_awaited_once_with(hass, unset, tts_voice="sv_SE-alma-medium")


async def test_the_piper_app_gets_alma_and_the_house_tempo(hass: HomeAssistant) -> None:
    from homeassistant.components.hassio import AddonInfo, AddonState

    def info(options: dict) -> AddonInfo:
        return AddonInfo(available=True, hostname="core-piper", options=options, state=AddonState.RUNNING, update_available=False, version="2.5.7")

    hass.config.components.add("hassio")
    manager = AsyncMock()
    manager.async_get_addon_info.return_value = info({**housevoice.PIPER_SHIPPED, "speaker": 0, "update_voices": True})
    with patch("homeassistant.components.hassio.AddonManager", return_value=manager):
        assert await housevoice.standard_piper(hass) is True
    manager.async_set_addon_options.assert_awaited_once_with(
        {"voice": "sv_SE-alma-medium", "length_scale": 1.11, "noise_scale": 1.0, "noise_w": 1.2, "speaker": 0, "update_voices": True}
    )
    manager.async_restart_addon.assert_awaited_once()

    # Someone chose the tempo themselves: it stays; the rest is still Piper's own.
    manager.reset_mock()
    manager.async_get_addon_info.return_value = info({**housevoice.PIPER_SHIPPED, "length_scale": 0.95})
    with patch("homeassistant.components.hassio.AddonManager", return_value=manager):
        assert await housevoice.standard_piper(hass) is True
    assert manager.async_set_addon_options.await_args.args[0]["length_scale"] == 0.95

    # Already the house's: nothing to do.
    manager.reset_mock()
    manager.async_get_addon_info.return_value = info(dict(housevoice.PIPER_STANDARD))
    with patch("homeassistant.components.hassio.AddonManager", return_value=manager):
        assert await housevoice.standard_piper(hass) is False
    manager.async_set_addon_options.assert_not_awaited()
