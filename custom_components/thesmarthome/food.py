"""The house's own food database: the shopping list, the week's dinners and recipes.

The app's Mat page uses it when Grocy is not running (Grocy's lists win when they are
there). The shopping list and the dinners are to-do lists in Home Assistant (todo.py), so
Assist and other apps can use them too; a dinner is an item with its day as due date.
Recipes are read and changed over the panels' websocket API.
"""

from __future__ import annotations

import uuid
from typing import Any

import voluptuous as vol
from homeassistant.components import websocket_api
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.storage import Store

from .const import DOMAIN
from .panels.const import DOMAIN as PANELS_DOMAIN

STORE_KEY = f"{DOMAIN}_food"
SIGNAL_FOOD = f"{DOMAIN}_food_changed"
LISTS = ("shopping", "plan")
DATA_KEY = f"{DOMAIN}_food_store"


class FoodStore:
    """The lists and recipes, saved in Home Assistant's storage."""

    def __init__(self, hass: HomeAssistant) -> None:
        self.hass = hass
        self._store: Store[dict[str, Any]] = Store(hass, 1, STORE_KEY)
        self.data: dict[str, list[dict[str, Any]]] = {"shopping": [], "plan": [], "recipes": []}

    async def async_load(self) -> None:
        saved = await self._store.async_load() or {}
        for key in self.data:
            if isinstance(saved.get(key), list):
                self.data[key] = [x for x in saved[key] if isinstance(x, dict)]

    @callback
    def changed(self) -> None:
        self._store.async_delay_save(lambda: self.data, 1)
        async_dispatcher_send(self.hass, SIGNAL_FOOD)

    # Recipes: a name, ingredients (one per line) and how to cook it.
    @callback
    def save_recipe(self, recipe: dict[str, Any]) -> dict[str, Any]:
        clean = {
            "id": recipe.get("id") or uuid.uuid4().hex,
            "name": str(recipe.get("name") or "").strip()[:120],
            "ingredients": [str(i).strip()[:120] for i in recipe.get("ingredients") or [] if str(i).strip()][:60],
            "steps": str(recipe.get("steps") or "").strip()[:4000],
            "servings": int(recipe.get("servings") or 0) or None,
        }
        if not clean["name"]:
            raise ValueError("name")
        recipes = self.data["recipes"]
        for i, old in enumerate(recipes):
            if old.get("id") == clean["id"]:
                recipes[i] = clean
                break
        else:
            recipes.append(clean)
        recipes.sort(key=lambda r: r["name"].casefold())
        self.changed()
        return clean

    @callback
    def delete_recipe(self, recipe_id: str) -> None:
        self.data["recipes"] = [r for r in self.data["recipes"] if r.get("id") != recipe_id]
        self.changed()


async def async_get_food(hass: HomeAssistant) -> FoodStore:
    store: FoodStore | None = hass.data.get(DATA_KEY)
    if store is None:
        store = FoodStore(hass)
        await store.async_load()
        hass.data[DATA_KEY] = store
    return store


@websocket_api.websocket_command({vol.Required("type"): f"{PANELS_DOMAIN}/recipes"})
@websocket_api.async_response
async def ws_recipes(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    store = await async_get_food(hass)
    connection.send_result(msg["id"], {"recipes": store.data["recipes"]})


@websocket_api.websocket_command({vol.Required("type"): f"{PANELS_DOMAIN}/recipe_save", vol.Required("recipe"): dict})
@websocket_api.async_response
async def ws_recipe_save(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    store = await async_get_food(hass)
    try:
        recipe = store.save_recipe(msg["recipe"])
    except ValueError:
        connection.send_error(msg["id"], "invalid", "A recipe needs a name")
        return
    connection.send_result(msg["id"], {"recipe": recipe})


@websocket_api.websocket_command({vol.Required("type"): f"{PANELS_DOMAIN}/recipe_delete", vol.Required("recipe_id"): str})
@websocket_api.async_response
async def ws_recipe_delete(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    store = await async_get_food(hass)
    store.delete_recipe(msg["recipe_id"])
    connection.send_result(msg["id"])


@callback
def register(hass: HomeAssistant) -> None:
    if hass.data.get(f"{DATA_KEY}_ws"):
        return
    hass.data[f"{DATA_KEY}_ws"] = True
    for handler in (ws_recipes, ws_recipe_save, ws_recipe_delete):
        websocket_api.async_register_command(hass, handler)
