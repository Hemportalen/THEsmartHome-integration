"""The house's own food database: the shopping list and dinners as to-do lists, and recipes."""

from pathlib import Path

from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.thesmarthome.const import CONF_MODULES, DOMAIN


async def _house(hass: HomeAssistant) -> None:
    (Path(hass.config.config_dir) / "configuration.yaml").write_text("homeassistant:\n  name: Home\n")
    entry = MockConfigEntry(domain=DOMAIN, options={CONF_MODULES: []})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


async def _items(hass: HomeAssistant, entity_id: str) -> list[dict]:
    r = await hass.services.async_call("todo", "get_items", {}, target={"entity_id": entity_id}, blocking=True, return_response=True)
    return r[entity_id]["items"]


async def test_lists(hass: HomeAssistant) -> None:
    await _house(hass)
    shop, plan = "todo.thesmarthome_shopping_list", "todo.thesmarthome_meal_plan"
    assert hass.states.get(shop) is not None and hass.states.get(plan) is not None

    await hass.services.async_call("todo", "add_item", {"item": "Mjölk"}, target={"entity_id": shop}, blocking=True)
    await hass.services.async_call("todo", "add_item", {"item": "Bröd"}, target={"entity_id": shop}, blocking=True)
    await hass.async_block_till_done()
    assert hass.states.get(shop).state == "2"
    await hass.services.async_call("todo", "update_item", {"item": "Mjölk", "status": "completed"}, target={"entity_id": shop}, blocking=True)
    await hass.services.async_call("todo", "remove_completed_items", {}, target={"entity_id": shop}, blocking=True)
    assert [i["summary"] for i in await _items(hass, shop)] == ["Bröd"]

    # A dinner is an item with its day.
    await hass.services.async_call("todo", "add_item", {"item": "Tacos", "due_date": "2026-12-25"}, target={"entity_id": plan}, blocking=True)
    await hass.services.async_call("todo", "add_item", {"item": "Lax", "due_date": "2026-12-23"}, target={"entity_id": plan}, blocking=True)
    items = await _items(hass, plan)
    assert [(i["summary"], i["due"]) for i in items] == [("Lax", "2026-12-23"), ("Tacos", "2026-12-25")]
    await hass.services.async_call("todo", "update_item", {"item": items[0]["uid"], "rename": "Fisksoppa"}, target={"entity_id": plan}, blocking=True)
    assert (await _items(hass, plan))[0]["summary"] == "Fisksoppa"


async def test_recipes(hass: HomeAssistant, hass_ws_client) -> None:
    await _house(hass)
    ws = await hass_ws_client(hass)
    await ws.send_json({"id": 1, "type": "thesmarthome_panels/recipe_save", "recipe": {"name": "Pannkakor", "ingredients": ["3 dl mjöl", "6 dl mjölk", "3 ägg", ""], "steps": "Vispa och stek."}})
    saved = (await ws.receive_json())["result"]["recipe"]
    assert saved["ingredients"] == ["3 dl mjöl", "6 dl mjölk", "3 ägg"]
    await ws.send_json({"id": 2, "type": "thesmarthome_panels/recipe_save", "recipe": {"name": ""}})
    assert not (await ws.receive_json())["success"]
    await ws.send_json({"id": 3, "type": "thesmarthome_panels/recipes"})
    assert [r["name"] for r in (await ws.receive_json())["result"]["recipes"]] == ["Pannkakor"]
    await ws.send_json({"id": 4, "type": "thesmarthome_panels/recipe_delete", "recipe_id": saved["id"]})
    assert (await ws.receive_json())["success"]
    await ws.send_json({"id": 5, "type": "thesmarthome_panels/recipes"})
    assert (await ws.receive_json())["result"]["recipes"] == []
