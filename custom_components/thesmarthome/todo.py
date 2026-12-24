"""The house's own shopping list and the week's dinners, as Home Assistant to-do lists (food.py)."""

from __future__ import annotations

import uuid
from typing import Any

from homeassistant.components.todo import TodoItem, TodoItemStatus, TodoListEntity, TodoListEntityFeature
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.util import dt as dt_util

from .const import KIND_HOUSE
from .devices import entry_kind
from .food import SIGNAL_FOOD, FoodStore, async_get_food
from .sensor import house_device

# The panels find the lists by these unique IDs.
SHOPPING_ID = "thesmarthome_shopping_list"
PLAN_ID = "thesmarthome_meal_plan"


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, add: AddEntitiesCallback) -> None:
    if entry_kind(entry) != KIND_HOUSE:
        return
    store = await async_get_food(hass)
    add([FoodList(entry, store, "shopping"), FoodList(entry, store, "plan")])


def _item(raw: dict[str, Any]) -> TodoItem:
    due = dt_util.parse_date(raw["due"]) if raw.get("due") else None
    return TodoItem(
        uid=raw["uid"],
        summary=raw.get("summary") or "",
        status=TodoItemStatus.COMPLETED if raw.get("status") == "completed" else TodoItemStatus.NEEDS_ACTION,
        due=due,
        description=raw.get("description") or None,
    )


def _raw(item: TodoItem, uid: str) -> dict[str, Any]:
    due = item.due.isoformat()[:10] if item.due else None
    return {
        "uid": uid,
        "summary": (item.summary or "").strip(),
        "status": "completed" if item.status == TodoItemStatus.COMPLETED else "needs_action",
        "due": due,
        "description": item.description or None,
    }


class FoodList(TodoListEntity):
    """The shopping list, or the dinners (an item per day, with the day as due date)."""

    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, entry: ConfigEntry, store: FoodStore, kind: str) -> None:
        self.store = store
        self.kind = kind
        shopping = kind == "shopping"
        self._attr_unique_id = SHOPPING_ID if shopping else PLAN_ID
        self._attr_translation_key = "shopping_list" if shopping else "meal_plan"
        self._attr_icon = "mdi:cart-outline" if shopping else "mdi:silverware-fork-knife"
        self._attr_device_info = house_device(entry)
        self.entity_id = "todo." + self._attr_unique_id
        features = (
            TodoListEntityFeature.CREATE_TODO_ITEM
            | TodoListEntityFeature.UPDATE_TODO_ITEM
            | TodoListEntityFeature.DELETE_TODO_ITEM
            | TodoListEntityFeature.MOVE_TODO_ITEM
            | TodoListEntityFeature.SET_DESCRIPTION_ON_ITEM
        )
        if not shopping:
            features |= TodoListEntityFeature.SET_DUE_DATE_ON_ITEM
        self._attr_supported_features = features

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(async_dispatcher_connect(self.hass, SIGNAL_FOOD, self._changed))

    @callback
    def _changed(self) -> None:
        self.async_write_ha_state()

    @property
    def _list(self) -> list[dict[str, Any]]:
        return self.store.data[self.kind]

    @property
    def todo_items(self) -> list[TodoItem]:
        items = self._list
        if self.kind == "plan":
            items = sorted(items, key=lambda r: r.get("due") or "9999")
        return [_item(r) for r in items]

    async def async_create_todo_item(self, item: TodoItem) -> None:
        self._list.append(_raw(item, uuid.uuid4().hex))
        self.store.changed()

    async def async_update_todo_item(self, item: TodoItem) -> None:
        for i, raw in enumerate(self._list):
            if raw["uid"] == item.uid:
                self._list[i] = _raw(item, raw["uid"])
                self.store.changed()
                return
        raise ValueError(f"No item {item.uid}")

    async def async_delete_todo_items(self, uids: list[str]) -> None:
        self.store.data[self.kind] = [r for r in self._list if r["uid"] not in uids]
        self.store.changed()

    async def async_move_todo_item(self, uid: str, previous_uid: str | None = None) -> None:
        items = self._list
        moving = next((r for r in items if r["uid"] == uid), None)
        if moving is None:
            return
        items.remove(moving)
        at = 0 if previous_uid is None else next((i + 1 for i, r in enumerate(items) if r["uid"] == previous_uid), len(items))
        items.insert(at, moving)
        self.store.changed()
