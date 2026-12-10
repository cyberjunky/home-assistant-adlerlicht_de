"""Base entity for the Adlerlicht integration."""

from __future__ import annotations

from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import BASE_URL, CONF_CITY_PATH, DOMAIN
from .coordinator import AdlerlichtCoordinator


def city_device_info(coordinator: AdlerlichtCoordinator) -> DeviceInfo:
    """Return the device that groups every entity of a configured city."""
    entry = coordinator.config_entry
    return DeviceInfo(
        identifiers={(DOMAIN, entry.entry_id)},
        entry_type=DeviceEntryType.SERVICE,
        manufacturer="adlerlicht.de",
        name=coordinator.city,
        model=coordinator.bundesland or "Deutschland",
        configuration_url=f"{BASE_URL}{entry.data[CONF_CITY_PATH]}",
    )


class AdlerlichtEntity(CoordinatorEntity[AdlerlichtCoordinator]):
    """An entity belonging to one configured city."""

    _attr_has_entity_name = True

    def __init__(self, coordinator: AdlerlichtCoordinator, key: str) -> None:
        """Initialise the entity for a configured city."""
        super().__init__(coordinator)
        entry_id = coordinator.config_entry.entry_id
        self._attr_unique_id = f"{entry_id}_{key}"
        self._attr_device_info = city_device_info(coordinator)
