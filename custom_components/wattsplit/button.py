"""Buttons: listen for a new appliance."""

from __future__ import annotations

from homeassistant.components.button import ButtonEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import WattSplitConfigEntry, WattSplitCoordinator
from .entity import GlobalEntity


async def async_setup_entry(
    hass: HomeAssistant,
    entry: WattSplitConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    coordinator = entry.runtime_data
    async_add_entities(
        [StartListeningButton(coordinator), FinishListeningButton(coordinator)]
    )


class StartListeningButton(GlobalEntity, ButtonEntity):
    """"I am about to switch an appliance on": WattSplit records what changes."""

    def __init__(self, coordinator: WattSplitCoordinator) -> None:
        super().__init__(coordinator, "start_listening")

    async def async_press(self) -> None:
        self.coordinator.start_listening()
        await self.coordinator.async_request_refresh()


class FinishListeningButton(GlobalEntity, ButtonEntity):
    """"I switched it off": WattSplit asks what it was, in Settings > Repairs."""

    def __init__(self, coordinator: WattSplitCoordinator) -> None:
        super().__init__(coordinator, "finish_listening")

    async def async_press(self) -> None:
        self.coordinator.finish_listening()
        await self.coordinator.async_request_refresh()
