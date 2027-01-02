"""Reuse what the user already told Home Assistant's Energy dashboard.

The dashboard knows which sensor is the grid power, which is the solar power,
and which appliances have an energy counter. That is exactly the information
WattSplit needs, so it should not have to be typed twice.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any

from homeassistant.config_entries import ConfigEntry, ConfigSubentry
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.storage import Store

from .const import (
    CONF_ENERGY_ENTITY,
    CONF_POWER_ENTITY,
    CONF_STATE_ENTITY,
    DOMAIN,
    SUBENTRY_APPLIANCE,
)
from .engine.energy_sync import plan_energy_sync
from .engine.states import pick_counter, pick_power_sensor, pick_state_entity

_LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True)
class EnergyDevice:
    name: str
    counter: str  # the energy sensor the dashboard uses for it


@dataclass(frozen=True)
class EnergyImport:
    grid: tuple[str, ...] = ()
    generation: tuple[str, ...] = ()
    battery: tuple[str, ...] = ()
    devices: tuple[EnergyDevice, ...] = ()


def _power_sensor(source: dict[str, Any]) -> str | None:
    return source.get("stat_rate") or (source.get("power_config") or {}).get("stat_rate")


# Home Assistant 2027.1 stores the preferences as "sources" and "devices", each
# with a "resource", and renames the source types. Older versions use
# "energy_sources" and "device_consumption".
_SOURCE_KINDS = {
    "grid": "grid",
    "solar": "solar",
    "battery": "battery",
    "meter": "grid",
    "production": "solar",
    "storage": "battery",
}


def _electricity_sources(prefs: dict[str, Any]) -> list[dict[str, Any]]:
    if "sources" not in prefs:
        return list(prefs.get("energy_sources", []))
    return [s for s in prefs["sources"] if s.get("resource") == "electricity"]


def _electricity_devices(prefs: dict[str, Any]) -> list[dict[str, Any]]:
    if "devices" not in prefs:
        return list(prefs.get("device_consumption", []))
    return [d for d in prefs["devices"] if d.get("resource") == "electricity"]


async def async_read_energy_dashboard(hass: HomeAssistant) -> EnergyImport | None:
    """What the Energy dashboard is configured with, or None if nothing/unavailable."""
    try:
        from homeassistant.components.energy.data import async_get_manager

        manager = await async_get_manager(hass)
    except Exception:  # noqa: BLE001 - the dashboard is optional, never fatal
        _LOGGER.debug("Energy dashboard preferences are not available", exc_info=True)
        return None
    prefs = manager.data
    if not prefs:
        return None

    grid: list[str] = []
    generation: list[str] = []
    battery: list[str] = []
    for source in _electricity_sources(prefs):
        power = _power_sensor(source)
        if not power:
            continue
        kind = _SOURCE_KINDS.get(source.get("type"))
        if kind == "grid":
            grid.append(power)
        elif kind == "solar":
            generation.append(power)
        elif kind == "battery":
            battery.append(power)
    devices = tuple(
        EnergyDevice(d.get("name") or d["stat_consumption"], d["stat_consumption"])
        for d in _electricity_devices(prefs)
        if d.get("stat_consumption")
    )
    return EnergyImport(tuple(grid), tuple(generation), tuple(battery), devices)


def appliances_from_dashboard(
    hass: HomeAssistant, entry: ConfigEntry, imported: EnergyImport
) -> tuple[list[ConfigSubentry], list[str]]:
    """Appliances to add for the dashboard's devices, and the names it could not.

    Each device keeps its dashboard name. Its on/off entity is guessed among the
    other entities of the same device, and its counter is the finest one the
    device offers. Devices already present (same counter or same on/off entity)
    are left alone.
    """
    registry = er.async_get(hass)
    taken = {
        v
        for sub in entry.subentries.values()
        for v in (sub.data.get(CONF_ENERGY_ENTITY), sub.data.get(CONF_STATE_ENTITY))
        if v
    }
    new: list[ConfigSubentry] = []
    skipped: list[str] = []
    for device in imported.devices:
        registered = registry.async_get(device.counter)
        if registered is None or registered.device_id is None:
            skipped.append(device.name)
            continue
        siblings = er.async_entries_for_device(registry, registered.device_id)
        described = []
        for sibling in siblings:
            state = hass.states.get(sibling.entity_id)
            described.append(
                (sibling.entity_id, state.state if state else "", dict(state.attributes) if state else {})
            )
        state_entity = pick_state_entity(described)
        counter = pick_counter((s.entity_id for s in siblings), device.counter)
        if state_entity is None:
            skipped.append(device.name)
            continue
        if counter in taken or state_entity in taken or device.counter in taken:
            continue
        taken.update((counter, state_entity, device.counter))
        # A device that already measures its power is metered, not estimated: link
        # that sensor alone (no counter to replay from history, issue #22).
        power = pick_power_sensor(
            (entity_id, attributes) for entity_id, _state, attributes in described
        )
        data = (
            {CONF_POWER_ENTITY: power}
            if power
            else {CONF_STATE_ENTITY: state_entity, CONF_ENERGY_ENTITY: counter}
        )
        new.append(
            ConfigSubentry(
                data=MappingProxyType(data),
                subentry_type=SUBENTRY_APPLIANCE,
                title=device.name,
                unique_id=device.counter,
            )
        )
    return new, skipped


async def async_export_estimates_to_energy(hass: HomeAssistant, entry: ConfigEntry) -> list[str]:
    """Add the estimated energy of appliances to the Energy dashboard, once.

    Only appliances that have no energy counter or power sensor of their own
    qualify (a pool pump, a shower): the others are already in the dashboard
    through their own counters, and adding the estimate too would count them
    twice. Existing devices are kept and nothing is ever removed. Returns the
    names added.
    """
    try:
        from homeassistant.components.energy.data import async_get_manager

        manager = await async_get_manager(hass)
    except Exception:  # noqa: BLE001 - the dashboard is optional, never fatal
        _LOGGER.debug("Energy dashboard preferences are not available", exc_info=True)
        return []
    if not manager.data:
        return []

    key = "devices" if "devices" in manager.data else "device_consumption"
    devices = list(manager.data.get(key, []))
    present = {d["stat_consumption"] for d in devices}
    registry = er.async_get(hass)
    added: list[str] = []
    for subentry in entry.subentries.values():
        if subentry.data.get(CONF_ENERGY_ENTITY) or subentry.data.get(CONF_POWER_ENTITY):
            continue
        entity_id = registry.async_get_entity_id(
            "sensor", DOMAIN, f"{subentry.subentry_id}_estimated_energy"
        )
        if entity_id and entity_id not in present:
            device = {"stat_consumption": entity_id, "name": subentry.title}
            if key == "devices":
                device["resource"] = "electricity"
            devices.append(device)
            added.append(subentry.title)
    if added:
        await manager.async_update({key: devices})
    return added


async def async_sync_energy(hass: HomeAssistant, entry: ConfigEntry, enabled: bool) -> None:
    """Keep the Energy dashboard in step with the appliances, adding and removing.

    Appliances without an energy counter or power sensor of their own are added as
    individual devices (the others are already in the dashboard through their own
    counters, and adding the estimate too would count them twice). Only what
    WattSplit added itself is ever removed: it is remembered, so an appliance that is
    deleted from WattSplit (or the integration itself) does not leave a broken entry,
    and a device the user added or removed by hand is left alone.
    """
    store: Store[dict[str, Any]] = Store(hass, 1, f"{DOMAIN}.{entry.entry_id}.energy")
    managed = set((await store.async_load() or {}).get("managed", []))
    if not enabled and not managed:
        return
    try:
        from homeassistant.components.energy.data import async_get_manager

        manager = await async_get_manager(hass)
    except Exception:  # noqa: BLE001 - the dashboard is optional, never fatal
        _LOGGER.debug("Energy dashboard preferences are not available", exc_info=True)
        return
    if not manager.data:
        return

    wanted: dict[str, str] = {}
    if enabled:
        registry = er.async_get(hass)
        for subentry in entry.subentries.values():
            if subentry.data.get(CONF_ENERGY_ENTITY) or subentry.data.get(CONF_POWER_ENTITY):
                continue
            entity_id = registry.async_get_entity_id(
                "sensor", DOMAIN, f"{subentry.subentry_id}_estimated_energy"
            )
            if entity_id:
                wanted[entity_id] = subentry.title

    key = "devices" if "devices" in manager.data else "device_consumption"
    devices = list(manager.data.get(key, []))
    updated, now_managed = plan_energy_sync(devices, wanted, managed)
    if key == "devices":
        updated = [d if "resource" in d else {**d, "resource": "electricity"} for d in updated]
    if updated != devices:
        await manager.async_update({key: updated})
    if now_managed != managed:
        await store.async_save({"managed": sorted(now_managed)})


async def async_forget_energy(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """The entry is being removed: take back what it added to the dashboard."""
    await async_sync_energy(hass, entry, False)
    await Store(hass, 1, f"{DOMAIN}.{entry.entry_id}.energy").async_remove()
