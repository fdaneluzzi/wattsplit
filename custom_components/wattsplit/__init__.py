"""WattSplit: per-appliance power inferred from whole-home consumption."""

from __future__ import annotations

import voluptuous as vol
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.exceptions import ServiceValidationError

from .const import CONF_SYNC_ENERGY, DOMAIN
from .coordinator import WattSplitConfigEntry, WattSplitCoordinator
from .energy_import import async_forget_energy, async_sync_energy

PLATFORMS = [Platform.SENSOR, Platform.BINARY_SENSOR, Platform.BUTTON]


async def async_setup_entry(hass: HomeAssistant, entry: WattSplitConfigEntry) -> bool:
    coordinator = WattSplitCoordinator(hass, entry)
    await coordinator.async_setup()
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator

    _register_services(hass)
    entry.async_on_unload(entry.add_update_listener(_async_reload))
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    await async_sync_energy(hass, entry, bool(entry.options.get(CONF_SYNC_ENERGY, False)))
    return True


async def async_remove_entry(hass: HomeAssistant, entry: WattSplitConfigEntry) -> None:
    """Take back what was added to the Energy dashboard."""
    await async_forget_energy(hass, entry)


async def async_unload_entry(hass: HomeAssistant, entry: WattSplitConfigEntry) -> bool:
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unloaded:
        await entry.runtime_data.async_shutdown()
    return unloaded


async def _async_reload(hass: HomeAssistant, entry: WattSplitConfigEntry) -> None:
    """Options or subentries changed: rebuild the engine from the edge log."""
    await hass.config_entries.async_reload(entry.entry_id)


def _loaded_coordinator(hass: HomeAssistant) -> WattSplitCoordinator:
    for entry in hass.config_entries.async_entries(DOMAIN):
        if getattr(entry, "runtime_data", None) is not None:
            return entry.runtime_data
    raise ServiceValidationError("WattSplit is not running")


def _register_services(hass: HomeAssistant) -> None:
    """Listening mode as actions too (for scripts and Developer tools)."""
    if hass.services.has_service(DOMAIN, "start_listening"):
        return

    async def start_listening(call: ServiceCall) -> None:
        _loaded_coordinator(hass).start_listening()

    async def finish_listening(call: ServiceCall) -> None:
        _loaded_coordinator(hass).finish_listening(call.data.get("name"))

    hass.services.async_register(DOMAIN, "start_listening", start_listening)
    hass.services.async_register(
        DOMAIN,
        "finish_listening",
        finish_listening,
        schema=vol.Schema({vol.Optional("name"): str}),
    )
